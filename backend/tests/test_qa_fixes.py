from datetime import date, timedelta
from decimal import Decimal
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_sales_invoice_edit_multiline_and_recalculation(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    cust = (
        await client.post(
            "/api/v1/sales/customers",
            json={"name": "Dhaka Dairy", "customer_type": "dairy_shop"},
            headers=auth,
        )
    ).json()

    inv = (
        await client.post(
            "/api/v1/sales/invoices",
            json={
                "customer_id": cust["customer_id"],
                "invoice_date": str(date.today()),
                "discount": 100.0,
                "lines": [
                    {
                        "item_type": "milk",
                        "description": "Morning milk",
                        "quantity": 50.0,
                        "unit_price": 80.0,
                    }
                ],
            },
            headers=auth,
        )
    ).json()
    inv_id = inv["invoice_id"]
    assert Decimal(inv["total_amount"]) == Decimal("3900.00")

    # Edit to multi-line invoice (morning + evening milk) and updated discount
    patched = await client.patch(
        f"/api/v1/sales/invoices/{inv_id}",
        json={
            "discount": 50.0,
            "lines": [
                {
                    "item_type": "milk",
                    "description": "Morning milk",
                    "quantity": 40.0,
                    "unit_price": 80.0,
                },
                {
                    "item_type": "milk",
                    "description": "Evening milk",
                    "quantity": 20.0,
                    "unit_price": 85.0,
                },
            ],
        },
        headers=auth,
    )
    assert patched.status_code == 200
    body = patched.json()
    assert len(body["lines"]) == 2
    assert Decimal(body["subtotal"]) == Decimal("4900.00")
    assert Decimal(body["discount"]) == Decimal("50.00")
    assert Decimal(body["total_amount"]) == Decimal("4850.00")


@pytest.mark.asyncio
async def test_purchase_evaluation_edit_and_market_price_basis(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}

    mp = await client.post(
        "/api/v1/evaluations/market-prices",
        json={
            "price_date": str(date.today()),
            "price_per_kg_net": 700.0,
            "price_basis": "dressed_meat",
            "source": "Road Bazar",
        },
        headers=auth,
    )
    assert mp.status_code == 201
    assert mp.json()["price_basis"] == "dressed_meat"

    ev = (
        await client.post(
            "/api/v1/evaluations",
            json={
                "evaluation_date": str(date.today()),
                "live_weight_kg": 350.0,
                "growth_potential": "good",
                "custom_net_weight_percent": 61.0,
                "offered_price": 125000.0,
                "market_price_per_kg": 700.0,
                "decision": "pending",
            },
            headers=auth,
        )
    ).json()
    ev_id = ev["evaluation_id"]

    # Edit live weight & offered price -> derived metrics recalculate
    patched = await client.patch(
        f"/api/v1/evaluations/{ev_id}",
        json={
            "live_weight_kg": 400.0,
            "custom_net_weight_percent": 60.0,
            "offered_price": 120000.0,
            "decision": "bought",
        },
        headers=auth,
    )
    assert patched.status_code == 200
    data = patched.json()
    assert Decimal(data["est_net_weight_kg"]) == Decimal("240.00")
    assert Decimal(data["net_price_per_kg"]) == Decimal("500.00")
    assert data["is_profitable"] is True
    assert data["decision"] == "bought"


@pytest.mark.asyncio
async def test_breeding_pregnancy_date_validation_and_calving_alert_clear(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Thakurgaon Shed", "capacity": 15},
            headers=auth,
        )
    ).json()
    cow = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "208",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today - timedelta(days=300)),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()
    cow_id = cow["cow_id"]
    # Female Cow with cow_type='Cow' automatically defaults to gives_milk=True with sessions
    assert cow["gives_milk"] is True
    assert len(cow["milking_sessions"]) == 3

    # Search matches shed name too
    search_res = (await client.get("/api/v1/herd/cows?search=Thakurgaon", headers=auth)).json()
    assert any(c["cow_id"] == cow_id for c in search_res)

    # Breeding date order check: seed_date < heat_date rejected
    bad_breed = await client.post(
        "/api/v1/health/breeding",
        json={
            "cow_id": cow_id,
            "heat_date": str(today),
            "seed_date": str(today - timedelta(days=1)),
            "method": "artificial_insemination",
            "semen_code": "S-100",
        },
        headers=auth,
    )
    assert bad_breed.status_code == 422

    # Pregnancy expected_calving < report_date rejected
    bad_preg = await client.post(
        "/api/v1/health/pregnancy",
        json={
            "cow_id": cow_id,
            "report_date": str(today),
            "status": "suspected",
            "expected_calving_date": str(today - timedelta(days=3)),
        },
        headers=auth,
    )
    assert bad_preg.status_code == 422

    # Create an overdue suspected pregnancy, then log a sibling calved report -> alert clears
    await client.post(
        "/api/v1/health/pregnancy",
        json={
            "cow_id": cow_id,
            "report_date": str(today - timedelta(days=30)),
            "status": "suspected",
            "expected_calving_date": str(today - timedelta(days=6)),
        },
        headers=auth,
    )
    dash1 = (await client.get("/api/v1/reports/dashboard", headers=auth)).json()
    assert dash1["breeding_alert_count"] == 1

    await client.post(
        "/api/v1/health/pregnancy",
        json={
            "cow_id": cow_id,
            "report_date": str(today - timedelta(days=2)),
            "status": "suspected",
            "actual_calving_date": str(today - timedelta(days=2)),
            "notes": "Done",
        },
        headers=auth,
    )
    dash2 = (await client.get("/api/v1/reports/dashboard", headers=auth)).json()
    assert dash2["breeding_alert_count"] == 0


@pytest.mark.asyncio
async def test_feed_stock_worker_advances_and_report_csvs(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    # 1. Feed stock restock + deduction
    cat = (
        await client.post(
            "/api/v1/feeding/categories",
            json={"name": "Silage", "name_bn": "সাইলেজ", "category_group": "food"},
            headers=auth,
        )
    ).json()
    ft = (
        await client.post(
            "/api/v1/feeding/feed-types",
            json={
                "category_id": cat["category_id"],
                "name": "Maize Silage",
                "name_bn": "ভুট্টা সাইলেজ",
                "unit": "kg",
                "unit_cost": 12.0,
                "stock_quantity": 0.0,
                "reorder_level": 50.0,
            },
            headers=auth,
        )
    ).json()
    ft_id = ft["feed_type_id"]

    restock = await client.post(
        "/api/v1/feeding/stock-entries",
        json={"feed_type_id": ft_id, "entry_date": str(today), "quantity_added": 200.0},
        headers=auth,
    )
    assert restock.status_code == 201

    feed_log = await client.post(
        "/api/v1/feeding/feeding-records",
        json={"feed_type_id": ft_id, "feeding_date": str(today), "quantity": 45.0},
        headers=auth,
    )
    assert feed_log.status_code == 201

    ft_after = (await client.get("/api/v1/feeding/feed-types", headers=auth)).json()
    matched_ft = next(x for x in ft_after if x["feed_type_id"] == ft_id)
    assert Decimal(matched_ft["stock_quantity"]) == Decimal("155.00")

    # 2. Worker advance (ogrim) + salary settlement with overtime & advance deduction
    worker = (
        await client.post(
            "/api/v1/labor/workers",
            json={
                "name": "Hasan Ali",
                "role": "caretaker",
                "join_date": str(today - timedelta(days=90)),
                "monthly_salary": 15000.0,
            },
            headers=auth,
        )
    ).json()
    w_id = worker["worker_id"]

    adv = await client.post(
        "/api/v1/labor/advances",
        json={"worker_id": w_id, "advance_date": str(today), "amount": 2500.0, "notes": "Ogrim"},
        headers=auth,
    )
    assert adv.status_code == 201

    w_check = (await client.get(f"/api/v1/labor/workers/{w_id}", headers=auth)).json()
    assert Decimal(w_check["outstanding_advance"]) == Decimal("2500.00")

    sal = await client.post(
        "/api/v1/labor/salary-payments",
        json={
            "worker_id": w_id,
            "pay_month": str(today.replace(day=1)),
            "base_salary": 15000.0,
            "absence_deduction": 0.0,
            "advance_deduction": 1500.0,
            "bonus": 1000.0,
            "overtime_pay": 500.0,
            "payroll_day_basis": "calendar",
            "paid_date": str(today),
            "status": "paid",
        },
        headers=auth,
    )
    assert sal.status_code == 201
    assert Decimal(sal.json()["net_paid"]) == Decimal("15000.00")

    w_after = (await client.get(f"/api/v1/labor/workers/{w_id}", headers=auth)).json()
    assert Decimal(w_after["outstanding_advance"]) == Decimal("1000.00")

    # 3. Herd & Milk summary CSV exports
    herd_csv = await client.get("/api/v1/reports/herd-summary/csv", headers=auth)
    assert herd_csv.status_code == 200
    assert "text/csv" in herd_csv.headers["content-type"]

    milk_csv = await client.get("/api/v1/reports/milk-summary/csv", headers=auth)
    assert milk_csv.status_code == 200
    assert "text/csv" in milk_csv.headers["content-type"]


@pytest.mark.asyncio
async def test_health_records_list_no_duplicates_after_create_and_archive(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Health Test Shed", "capacity": 10},
            headers=auth,
        )
    ).json()
    cow = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "H-208",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()

    r1 = await client.post(
        "/api/v1/health/records",
        json={
            "cow_id": cow["cow_id"],
            "record_type": "checkup",
            "record_date": str(today),
            "cost": 10.0,
        },
        headers=auth,
    )
    assert r1.status_code == 201
    r1_id = r1.json()["health_id"]

    # Repeated list calls return exact single set without duplicates
    for _ in range(3):
        rows = (await client.get("/api/v1/health/records", headers=auth)).json()
        ids = [row["health_id"] for row in rows]
        assert ids == [r1_id]

    # Archive removes it cleanly
    arch = await client.patch(
        f"/api/v1/health/records/{r1_id}",
        json={"is_archived": True},
        headers=auth,
    )
    assert arch.status_code == 200
    assert (await client.get("/api/v1/health/records", headers=auth)).json() == []


@pytest.mark.asyncio
async def test_purchase_evaluation_decision_persists_all_values(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    for decision in ("pending", "bought", "returned"):
        created = await client.post(
            "/api/v1/evaluations",
            json={
                "evaluation_date": str(today),
                "live_weight_kg": 350.0,
                "growth_potential": "good",
                "custom_net_weight_percent": 61.0,
                "offered_price": 10000.0,
                "market_price_per_kg": 300.0,
                "decision": decision,
            },
            headers=auth,
        )
        assert created.status_code == 201
        ev = created.json()
        assert ev["decision"] == decision

        # Edit decision and verify persistence (returned is terminal once set)
        if decision != "returned":
            new_decision = "bought" if decision == "pending" else "pending"
            patched = await client.patch(
                f"/api/v1/evaluations/{ev['evaluation_id']}",
                json={"decision": new_decision},
                headers=auth,
            )
            assert patched.status_code == 200
            assert patched.json()["decision"] == new_decision


@pytest.mark.asyncio
async def test_milk_session_batch_voiding_and_totals(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Milking Shed", "capacity": 10},
            headers=auth,
        )
    ).json()

    cow_a = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "M-208",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()
    cow_b = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "M-322",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()

    # Record a 4.00 L morning session split across 2 cows
    save_res = await client.post(
        "/api/v1/sales/milk/batches",
        json={
            "production_date": str(today),
            "session": "morning",
            "total_liters": 4.00,
            "cow_ids": [cow_a["cow_id"], cow_b["cow_id"]],
        },
        headers=auth,
    )
    assert save_res.status_code == 200
    assert Decimal(save_res.json()["total_liters"]) == Decimal("4.00")

    dash_before = (await client.get("/api/v1/reports/dashboard", headers=auth)).json()
    assert Decimal(dash_before["milk_today_liters"]) == Decimal("4.00")

    # Voiding without reason is rejected
    bad_void = await client.post(
        "/api/v1/sales/milk/batches/void",
        json={
            "production_date": str(today),
            "session": "morning",
            "void_reason": "   ",
        },
        headers=auth,
    )
    assert bad_void.status_code == 422

    # Void the session with a reason
    void_res = await client.post(
        "/api/v1/sales/milk/batches/void",
        json={
            "production_date": str(today),
            "session": "morning",
            "void_reason": "Duplicate test entry",
        },
        headers=auth,
    )
    assert void_res.status_code == 200
    assert void_res.json()["is_void"] is True
    assert void_res.json()["void_reason"] == "Duplicate test entry"

    # Excluded from active batch list and dashboard totals
    active_batches = (await client.get("/api/v1/sales/milk/batches", headers=auth)).json()
    assert active_batches == []

    dash_after = (await client.get("/api/v1/reports/dashboard", headers=auth)).json()
    assert Decimal(dash_after["milk_today_liters"]) == Decimal("0.00")

    # Visible when include_voided=true
    all_batches = (
        await client.get("/api/v1/sales/milk/batches?include_voided=true", headers=auth)
    ).json()
    assert len(all_batches) == 1
    assert all_batches[0]["is_void"] is True
    assert all_batches[0]["void_reason"] == "Duplicate test entry"


@pytest.mark.asyncio
async def test_cow_sex_type_category_validation_and_sire_eligibility(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Validation Shed", "capacity": 10},
            headers=auth,
        )
    ).json()

    # Female cow with male cow_type rejected
    bad_female = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "V-398",
            "sex": "female",
            "category": "dairy",
            "cow_type": "Bull Calf",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(today),
            "warehouse_id": wh["warehouse_id"],
            "initial_weight_kg": 420.0,
        },
        headers=auth,
    )
    assert bad_female.status_code == 422

    # Male cow with female cow_type rejected
    bad_male = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "V-399",
            "sex": "male",
            "category": "beef",
            "cow_type": "Heifer",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(today),
            "warehouse_id": wh["warehouse_id"],
            "initial_weight_kg": 420.0,
        },
        headers=auth,
    )
    assert bad_male.status_code == 422

    # Unknown category rejected
    bad_cat = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "V-400",
            "sex": "female",
            "category": "invalid_category",
            "cow_type": "Cow",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(today),
            "warehouse_id": wh["warehouse_id"],
            "initial_weight_kg": 420.0,
        },
        headers=auth,
    )
    assert bad_cat.status_code == 422

    # Create valid female cow, valid male Bull, and valid male Bull Calf
    female = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "V-F1",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()
    bull = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "V-B1",
                "sex": "male",
                "category": "beef",
                "cow_type": "Bull",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()
    bull_calf = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "V-BC1",
                "sex": "male",
                "category": "beef",
                "cow_type": "Bull Calf",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()

    # Updating female cow to Bull fails
    bad_patch = await client.patch(
        f"/api/v1/herd/cows/{female['cow_id']}",
        json={"cow_type": "Bull"},
        headers=auth,
    )
    assert bad_patch.status_code == 422

    # Sire registry only lists eligible active male Bull, not female or Bull Calf
    sires = (await client.get("/api/v1/health/sires", headers=auth)).json()
    sire_cow_ids = {s["cow_id"] for s in sires if s["cow_id"]}
    assert bull["cow_id"] in sire_cow_ids
    assert female["cow_id"] not in sire_cow_ids
    assert bull_calf["cow_id"] not in sire_cow_ids

    # Registering female or Bull Calf as on-farm sire is rejected
    bad_sire = await client.post(
        "/api/v1/health/sires",
        json={"source_type": "on_farm", "cow_id": female["cow_id"]},
        headers=auth,
    )
    assert bad_sire.status_code == 422


@pytest.mark.asyncio
async def test_animal_sale_invoice_marks_cow_sold_and_clears_milking(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Sale Test Shed", "capacity": 10},
            headers=auth,
        )
    ).json()
    cow = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "S-208",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()
    assert cow["status"] == "active"
    assert cow["gives_milk"] is True

    cust = (
        await client.post(
            "/api/v1/sales/customers",
            json={"name": "Rahim Buyer", "phone": "01700000000", "customer_type": "meat_buyer"},
            headers=auth,
        )
    ).json()

    inv = (
        await client.post(
            "/api/v1/sales/invoices",
            json={
                "customer_id": cust["customer_id"],
                "invoice_date": str(today),
                "lines": [
                    {
                        "item_type": "animal",
                        "cow_id": cow["cow_id"],
                        "description": "Cow S-208",
                        "quantity": 1,
                        "unit_price": 300000,
                    }
                ],
            },
            headers=auth,
        )
    ).json()

    # Issuing the invoice marks the cow sold and clears milking roster flags
    issued = await client.patch(
        f"/api/v1/sales/invoices/{inv['invoice_id']}/status",
        json={"status": "issued"},
        headers=auth,
    )
    assert issued.status_code == 200

    cow_after_issue = (await client.get(f"/api/v1/herd/cows/{cow['cow_id']}", headers=auth)).json()
    assert cow_after_issue["status"] == "sold"
    assert cow_after_issue["gives_milk"] is False
    assert cow_after_issue["milking_sessions"] == []
    assert cow_after_issue["buyer_name"] == "Rahim Buyer"

    # Active cows list excludes sold cow
    active_cows = (await client.get("/api/v1/herd/cows?status=active", headers=auth)).json()
    assert all(c["cow_id"] != cow["cow_id"] for c in active_cows)

    # Paying the invoice keeps cow sold and non-milking
    paid = await client.post(
        f"/api/v1/sales/invoices/{inv['invoice_id']}/payments",
        json={"payment_date": str(today), "amount": 300000, "payment_method": "cash"},
        headers=auth,
    )
    assert paid.status_code == 201
    cow_after_pay = (await client.get(f"/api/v1/herd/cows/{cow['cow_id']}", headers=auth)).json()
    assert cow_after_pay["status"] == "sold"
    assert cow_after_pay["gives_milk"] is False


@pytest.mark.asyncio
async def test_cow_create_initial_weight_writes_weight_history(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Weight Test Shed", "capacity": 10},
            headers=auth,
        )
    ).json()
    cow = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "W-101",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today),
                "warehouse_id": wh["warehouse_id"],
                "initial_weight_kg": 325.5,
            },
            headers=auth,
        )
    )
    assert cow.status_code == 201
    data = cow.json()
    assert Decimal(data["latest_weight_kg"]) == Decimal("325.50")
    assert len(data["weight_records"]) == 1
    assert Decimal(data["weight_records"][0]["weight_kg"]) == Decimal("325.50")
