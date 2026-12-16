from datetime import date, timedelta
from decimal import Decimal
import pytest
from httpx import AsyncClient


AUTH_HEADERS = {"Authorization": "Bearer dev-user:admin"}


async def _setup_farm(client: AsyncClient):
    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Main Shed", "name_bn": "প্রধান শেড", "housing_type": "tie_stall", "capacity": 50},
        headers=AUTH_HEADERS,
    )
    assert wh_resp.status_code == 201
    wh_id = wh_resp.json()["warehouse_id"]

    cat_resp = await client.post(
        "/api/v1/feeding/categories",
        json={"name": "Green Grass", "name_bn": "ঘাস", "category_group": "food"},
        headers=AUTH_HEADERS,
    )
    assert cat_resp.status_code == 201
    cat_id = cat_resp.json()["category_id"]

    feed_resp = await client.post(
        "/api/v1/feeding/feed-types",
        json={
            "category_id": cat_id,
            "name": "Green Grass",
            "name_bn": "ঘাস",
            "unit": "kg",
            "feed_category": "roughage",
            "unit_cost": 20.00,
            "stock_quantity": 100.00,
            "reorder_level": 25.00,
        },
        headers=AUTH_HEADERS,
    )
    assert feed_resp.status_code == 201
    feed = feed_resp.json()

    groups = (await client.get("/api/v1/herd/cow-weight-groups", headers=AUTH_HEADERS)).json()
    return wh_id, cat_id, feed, groups


@pytest.mark.asyncio
async def test_1_2_weight_group_boundaries_and_auto_derivation(client: AsyncClient):
    wh_id, _, _, groups = await _setup_farm(client)
    g3 = next(g for g in groups if g["sort_order"] == 3)  # 300-<400
    g4 = next(g for g in groups if g["sort_order"] == 4)  # 400-<500

    # 2. Cow without group or initial weight cannot be saved
    bad_cow = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "NO-GRP-01",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "warehouse_id": wh_id,
        },
        headers=AUTH_HEADERS,
    )
    assert bad_cow.status_code == 422

    # 1. Boundary: 399.9 kg -> G3, 400.0 kg -> G4
    c1 = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "BND-399",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "warehouse_id": wh_id,
            "initial_weight_kg": 399.9,
        },
        headers=AUTH_HEADERS,
    )
    assert c1.status_code == 201
    assert c1.json()["weight_group_id"] == g3["weight_group_id"]

    c2 = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "BND-400",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "warehouse_id": wh_id,
            "initial_weight_kg": 400.0,
        },
        headers=AUTH_HEADERS,
    )
    assert c2.status_code == 201
    assert c2.json()["weight_group_id"] == g4["weight_group_id"]

    # Overlapping weight group is rejected
    overlap = await client.post(
        "/api/v1/herd/cow-weight-groups",
        json={"name_en": "Bad", "name_bn": "ভুল", "min_kg": 350, "max_kg": 450, "sort_order": 9},
        headers=AUTH_HEADERS,
    )
    assert overlap.status_code == 422

    # Weight entry auto-derives group (399.9 -> 410.0 moves to G4)
    w_resp = await client.post(
        f"/api/v1/herd/cows/{c1.json()['cow_id']}/weight",
        json={"weigh_date": str(date.today()), "weight_kg": 410.0, "source": "scale"},
        headers=AUTH_HEADERS,
    )
    assert w_resp.status_code == 201
    updated = (await client.get(f"/api/v1/herd/cows/{c1.json()['cow_id']}", headers=AUTH_HEADERS)).json()
    assert updated["weight_group_id"] == g4["weight_group_id"]


@pytest.mark.asyncio
async def test_3_4_5_12_plan_confirm_allocations_and_zero_group(client: AsyncClient):
    wh_id, _, feed, groups = await _setup_farm(client)
    g1 = next(g for g in groups if g["sort_order"] == 1)  # <200: 6 kg
    g3 = next(g for g in groups if g["sort_order"] == 3)  # 300-<400: 10 kg
    g4 = next(g for g in groups if g["sort_order"] == 4)  # 400-<500: 15 kg

    for gid, kg in [(g1["weight_group_id"], 6), (g3["weight_group_id"], 10), (g4["weight_group_id"], 15)]:
        r = await client.post(
            "/api/v1/feeding/ration-rules",
            json={"weight_group_id": gid, "feed_type_id": feed["feed_type_id"], "daily_kg_per_cow": kg},
            headers=AUTH_HEADERS,
        )
        assert r.status_code == 201

    # 4 active cows + 1 sold cow (excluded) + 0 cows in G2/G5
    for tag, w, status_val in [
        ("A", 150, "active"),
        ("B", 305, "active"),
        ("C", 395, "active"),
        ("D", 450, "active"),
        ("SOLD-1", 440, "sold"),
    ]:
        resp = await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": tag,
                "sex": "female",
                "category": "dairy",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(date.today()),
                "warehouse_id": wh_id,
                "initial_weight_kg": w,
                "status": status_val,
            },
            headers=AUTH_HEADERS,
        )
        assert resp.status_code == 201

    today_str = str(date.today())
    plan = (await client.get(f"/api/v1/feeding/daily-plan?feeding_date={today_str}&shift=all_day", headers=AUTH_HEADERS)).json()
    assert len(plan["items"]) == 1
    item = plan["items"][0]
    # 6 + 10 + 10 + 15 = 41 kg; sold cow excluded; zero-cow groups plan 0 kg without error
    assert Decimal(str(item["planned_total_kg"])) == Decimal("41")

    # Confirm 36.9 kg (90% of 41)
    confirm = await client.post(
        "/api/v1/feeding/daily-feeding/confirm",
        json={
            "feeding_date": today_str,
            "shift": "all_day",
            "items": [{"feed_type_id": feed["feed_type_id"], "planned_kg": 41, "actual_kg": 36.9}],
        },
        headers=AUTH_HEADERS,
    )
    assert confirm.status_code == 201
    c_item = confirm.json()["items"][0]
    assert Decimal(str(c_item["variance_kg"])) == Decimal("-4.1")
    assert Decimal(str(c_item["consumed_cost"])) == Decimal("738.00")

    # Stock deducted to 63.1 kg
    feeds = (await client.get("/api/v1/feeding/feed-types", headers=AUTH_HEADERS)).json()
    assert Decimal(str(feeds[0]["stock_quantity"])) == Decimal("63.10")

    # Allocation sum equals consumption cost, and heavier cow C (395 kg) gets more than B (305 kg)
    cows = (await client.get("/api/v1/herd/cows", headers=AUTH_HEADERS)).json()
    cow_b = next(c for c in cows if c["current_tag_number"] == "B")
    cow_c = next(c for c in cows if c["current_tag_number"] == "C")
    detail_b = (await client.get(f"/api/v1/herd/cows/{cow_b['cow_id']}", headers=AUTH_HEADERS)).json()
    detail_c = (await client.get(f"/api/v1/herd/cows/{cow_c['cow_id']}", headers=AUTH_HEADERS)).json()
    assert Decimal(str(detail_c["estimated_feed_cost_total"])) > Decimal(str(detail_b["estimated_feed_cost_total"]))

    total_alloc = Decimal("0")
    for c in cows:
        d = (await client.get(f"/api/v1/herd/cows/{c['cow_id']}", headers=AUTH_HEADERS)).json()
        total_alloc += Decimal(str(d["estimated_feed_cost_total"]))
    assert total_alloc == Decimal("738.00")


@pytest.mark.asyncio
async def test_6_7_10_11_13_snapshots_shifts_dates_and_edit_audit(client: AsyncClient):
    wh_id, _, feed, groups = await _setup_farm(client)
    g4 = next(g for g in groups if g["sort_order"] == 4)

    rule = (await client.post(
        "/api/v1/feeding/ration-rules",
        json={"weight_group_id": g4["weight_group_id"], "feed_type_id": feed["feed_type_id"], "daily_kg_per_cow": 10},
        headers=AUTH_HEADERS,
    )).json()

    cow = (await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "SNAP-01",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today() - timedelta(days=10)),
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=AUTH_HEADERS,
    )).json()

    # 11. Future-dated feeding blocked
    tomorrow = str(date.today() + timedelta(days=1))
    fut = await client.post(
        "/api/v1/feeding/daily-feeding/confirm",
        json={"feeding_date": tomorrow, "shift": "all_day", "items": [{"feed_type_id": feed["feed_type_id"], "planned_kg": 10, "actual_kg": 10}]},
        headers=AUTH_HEADERS,
    )
    assert fut.status_code == 422

    # Backdated feeding (yesterday)
    yesterday = str(date.today() - timedelta(days=1))
    y_conf = await client.post(
        "/api/v1/feeding/daily-feeding/confirm",
        json={"feeding_date": yesterday, "shift": "morning", "items": [{"feed_type_id": feed["feed_type_id"], "planned_kg": 5, "actual_kg": 5}]},
        headers=AUTH_HEADERS,
    )
    assert y_conf.status_code == 201
    log_id = y_conf.json()["feeding_log_id"]

    # 10. Evening shift saves without duplicate warning; duplicate morning warns
    e_conf = await client.post(
        "/api/v1/feeding/daily-feeding/confirm",
        json={"feeding_date": yesterday, "shift": "evening", "items": [{"feed_type_id": feed["feed_type_id"], "planned_kg": 5, "actual_kg": 5}]},
        headers=AUTH_HEADERS,
    )
    assert e_conf.status_code == 201
    assert e_conf.json()["duplicate_shift_warning"] is False

    dup_conf = await client.post(
        "/api/v1/feeding/daily-feeding/confirm",
        json={"feeding_date": yesterday, "shift": "morning", "items": [{"feed_type_id": feed["feed_type_id"], "planned_kg": 5, "actual_kg": 5}]},
        headers=AUTH_HEADERS,
    )
    assert dup_conf.status_code == 201
    assert dup_conf.json()["duplicate_shift_warning"] is True

    # 6 & 7. Change weight group and ration today -> yesterday's log and allocation unchanged
    await client.patch(
        f"/api/v1/feeding/ration-rules/{rule['ration_rule_id']}",
        json={"daily_kg_per_cow": 20},
        headers=AUTH_HEADERS,
    )
    await client.post(
        f"/api/v1/herd/cows/{cow['cow_id']}/weight",
        json={"weigh_date": str(date.today()), "weight_kg": 520.0, "source": "scale"},
        headers=AUTH_HEADERS,
    )
    logs = (await client.get("/api/v1/feeding/daily-feeding/logs", headers=AUTH_HEADERS)).json()
    y_log = next(l for l in logs if l["feeding_log_id"] == log_id)
    assert Decimal(str(y_log["items"][0]["planned_kg"])) == Decimal("5")
    assert Decimal(str(y_log["total_cost"])) == Decimal("100.00")

    # 13. Edit confirmed log -> recomputes stock delta, allocations, and writes audit entry
    item_id = y_log["items"][0]["feeding_log_item_id"]
    edit_resp = await client.patch(
        f"/api/v1/feeding/daily-feeding/{log_id}",
        json={"items": [{"feeding_log_item_id": item_id, "actual_kg": 8, "leftover_kg": 0}]},
        headers=AUTH_HEADERS,
    )
    assert edit_resp.status_code == 200
    assert Decimal(str(edit_resp.json()["total_cost"])) == Decimal("160.00")

    audit_resp = await client.get(f"/api/v1/audit/feeding-logs/{log_id}/changes", headers=AUTH_HEADERS)
    assert audit_resp.status_code == 200
    assert len(audit_resp.json()) == 1


@pytest.mark.asyncio
async def test_8_9_negative_stock_weighted_avg_and_no_double_count(client: AsyncClient):
    wh_id, cat_id, feed, groups = await _setup_farm(client)
    g4 = next(g for g in groups if g["sort_order"] == 4)

    await client.post(
        "/api/v1/feeding/ration-rules",
        json={"weight_group_id": g4["weight_group_id"], "feed_type_id": feed["feed_type_id"], "daily_kg_per_cow": 120},
        headers=AUTH_HEADERS,
    )
    await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "NEG-01",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "warehouse_id": wh_id,
            "initial_weight_kg": 430.0,
        },
        headers=AUTH_HEADERS,
    )

    # 8. Feeding 120 kg when stock is 100 kg -> warns and flags fallback cost
    today_str = str(date.today())
    conf = await client.post(
        "/api/v1/feeding/daily-feeding/confirm",
        json={"feeding_date": today_str, "shift": "all_day", "items": [{"feed_type_id": feed["feed_type_id"], "planned_kg": 120, "actual_kg": 120}]},
        headers=AUTH_HEADERS,
    )
    assert conf.status_code == 201
    c_item = conf.json()["items"][0]
    assert c_item["stock_below_zero"] is True
    assert c_item["cost_source"] == "fallback"

    # Purchase 50 kg at ৳30/kg when stock is -20 kg -> deficit_flagged=True, unit_cost resets to 30.00 (no division by zero or negative-stock corruption)
    purch = await client.post(
        "/api/v1/feeding/stock-entries",
        json={"feed_type_id": feed["feed_type_id"], "entry_date": today_str, "quantity_added": 50, "unit_cost": 30.00},
        headers=AUTH_HEADERS,
    )
    assert purch.status_code == 201
    assert purch.json()["deficit_flagged"] is True

    ft_after = (await client.get("/api/v1/feeding/feed-types", headers=AUTH_HEADERS)).json()[0]
    assert Decimal(str(ft_after["stock_quantity"])) == Decimal("30.00")
    assert Decimal(str(ft_after["unit_cost"])) == Decimal("30.00")

    # 9. Food-group expense blocked in /feeding/expenses; profitability separates cash purchases from consumed cost
    bad_exp = await client.post(
        "/api/v1/feeding/expenses",
        json={"category_id": cat_id, "expense_date": today_str, "amount": 500},
        headers=AUTH_HEADERS,
    )
    assert bad_exp.status_code == 422

    prof = (await client.get(f"/api/v1/reports/profitability?start_date={today_str}&end_date={today_str}", headers=AUTH_HEADERS)).json()
    assert Decimal(str(prof["feed_consumption_cost"])) == Decimal("2400.00")
    assert Decimal(str(prof["feed_purchases_cash"])) == Decimal("1500.00")
    assert Decimal(str(prof["total_costs"])) == Decimal("2400.00")
