import uuid
from datetime import date, timedelta
from decimal import Decimal
import pytest
from httpx import AsyncClient

from app.core.config import Settings
from app.services.evaluation_service import calculate_evaluation_metrics


def test_supabase_pooler_url_configuration():
    settings = Settings(
        DATABASE_URL="postgresql://postgres:secret@aws-0-us-east-1.pooler.supabase.com:6543/postgres?pgbouncer=true"
    )

    assert "pgbouncer" not in settings.async_database_url
    assert "sslmode" not in settings.async_database_url
    assert settings.database_connect_args["ssl"] == "require"


@pytest.mark.asyncio
async def test_evaluation_calculation_logic():
    # Test "good" growth potential (61% net weight)
    # Live weight: 500 kg -> 305 kg net
    # Offered price: 180,000 BDT -> 590.16 BDT/kg
    # Market price: 650 BDT/kg -> Profitable!
    res = calculate_evaluation_metrics(
        live_weight_kg=Decimal("500.00"),
        growth_potential="good",
        offered_price=Decimal("180000.00"),
        market_price_per_kg=Decimal("650.00"),
    )
    assert res.net_weight_percent == Decimal("61.00")
    assert res.est_net_weight_kg == Decimal("305.00")
    assert res.net_price_per_kg == Decimal("590.16")
    assert res.is_profitable is True
    assert res.price_difference_per_kg == Decimal("59.84")

    # Test "poor" growth potential (54.5% net weight)
    # Live weight: 400 kg -> 218 kg net
    # Offered price: 150,000 BDT -> 688.07 BDT/kg
    # Market price: 650 BDT/kg -> Not Profitable!
    res_poor = calculate_evaluation_metrics(
        live_weight_kg=Decimal("400.00"),
        growth_potential="poor",
        offered_price=Decimal("150000.00"),
        market_price_per_kg=Decimal("650.00"),
    )
    assert res_poor.net_weight_percent == Decimal("54.50")
    assert res_poor.est_net_weight_kg == Decimal("218.00")
    assert res_poor.net_price_per_kg == Decimal("688.07")
    assert res_poor.is_profitable is False


@pytest.mark.asyncio
async def test_cow_lifecycle_and_invoicing_flow(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}

    # 1. Create a warehouse
    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Test Shed A", "housing_type": "tie_stall", "capacity": 20},
        headers=auth_headers,
    )
    assert wh_resp.status_code == 201
    wh_id = wh_resp.json()["warehouse_id"]

    # 2. Create an active cow
    cow_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "COW-001",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "warehouse_id": wh_id,
            "status": "active",
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert cow_resp.status_code == 201
    cow_data = cow_resp.json()
    cow_id = cow_data["cow_id"]
    assert cow_data["status"] == "active"
    assert "id_history" not in cow_data
    assert len(cow_data["warehouse_history"]) == 1

    # 3. Create a customer
    cust_resp = await client.post(
        "/api/v1/sales/customers",
        json={"name": "Abdul Karim", "phone": "01711000000", "customer_type": "meat_buyer"},
        headers=auth_headers,
    )
    assert cust_resp.status_code == 201
    cust_id = cust_resp.json()["customer_id"]

    # 4. Create an invoice selling COW-001
    inv_resp = await client.post(
        "/api/v1/sales/invoices",
        json={
            "customer_id": cust_id,
            "invoice_date": str(date.today()),
            "discount": 5000.0,
            "notes": "Cow sale",
            "lines": [
                {
                    "item_type": "animal",
                    "cow_id": cow_id,
                    "description": "Bull/Cow sale COW-001",
                    "quantity": 1.0,
                    "unit_price": 125000.0,
                }
            ],
        },
        headers=auth_headers,
    )
    assert inv_resp.status_code == 201
    inv_data = inv_resp.json()
    inv_id = inv_data["invoice_id"]
    assert inv_data["status"] == "draft"
    assert Decimal(inv_data["subtotal"]) == Decimal("125000.00")
    assert Decimal(inv_data["discount"]) == Decimal("5000.00")
    assert Decimal(inv_data["total_amount"]) == Decimal("120000.00")
    assert Decimal(inv_data["paid_amount"]) == Decimal("0.00")

    # Verify cow is still active while invoice is draft
    c_check = await client.get(f"/api/v1/herd/cows/{cow_id}", headers=auth_headers)
    assert c_check.json()["status"] == "active"

    # 5. Issue the invoice -> cow status must transition to 'sold'
    issue_resp = await client.patch(
        f"/api/v1/sales/invoices/{inv_id}/status",
        json={"status": "issued"},
        headers=auth_headers,
    )
    assert issue_resp.status_code == 200
    assert issue_resp.json()["status"] == "issued"

    c_sold_check = await client.get(f"/api/v1/herd/cows/{cow_id}", headers=auth_headers)
    assert c_sold_check.json()["status"] == "sold"

    # 6. Record partial payment
    pay1_resp = await client.post(
        f"/api/v1/sales/invoices/{inv_id}/payments",
        json={
            "payment_date": str(date.today()),
            "amount": 50000.0,
            "payment_method": "bKash",
            "reference_number": "TRX998877",
        },
        headers=auth_headers,
    )
    assert pay1_resp.status_code == 201

    inv_after_pay1 = await client.get(f"/api/v1/sales/invoices/{inv_id}", headers=auth_headers)
    assert inv_after_pay1.json()["status"] == "partially_paid"
    assert Decimal(inv_after_pay1.json()["paid_amount"]) == Decimal("50000.00")
    assert Decimal(inv_after_pay1.json()["outstanding_balance"]) == Decimal("70000.00")

    # 7. Complete the payment
    pay2_resp = await client.post(
        f"/api/v1/sales/invoices/{inv_id}/payments",
        json={
            "payment_date": str(date.today()),
            "amount": 70000.0,
            "payment_method": "cash",
        },
        headers=auth_headers,
    )
    assert pay2_resp.status_code == 201

    inv_after_pay2 = await client.get(f"/api/v1/sales/invoices/{inv_id}", headers=auth_headers)
    assert inv_after_pay2.json()["status"] == "paid"
    assert Decimal(inv_after_pay2.json()["paid_amount"]) == Decimal("120000.00")
    assert Decimal(inv_after_pay2.json()["outstanding_balance"]) == Decimal("0.00")


@pytest.mark.asyncio
async def test_breeding_source_exclusivity(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}

    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Breeding Shed", "housing_type": "tie_stall", "capacity": 10},
        headers=auth_headers,
    )
    wh_id = wh_resp.json()["warehouse_id"]

    cow_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "DAM-01",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "warehouse_id": wh_id,
            "status": "active",
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    cow_id = cow_resp.json()["cow_id"]

    # Attempt with NEITHER sire_id nor semen_code -> Must fail
    fail_neither = await client.post(
        "/api/v1/health/breeding",
        json={
            "cow_id": cow_id,
            "seed_date": str(date.today()),
            "method": "artificial_insemination",
        },
        headers=auth_headers,
    )
    assert fail_neither.status_code == 422

    # Attempt with valid semen_code -> Success
    success_semen = await client.post(
        "/api/v1/health/breeding",
        json={
            "cow_id": cow_id,
            "seed_date": str(date.today()),
            "method": "artificial_insemination",
            "semen_code": "HOLSTEIN-BRAC-99",
            "semen_provider": "BRAC AI Service",
            "cost": 850.0,
        },
        headers=auth_headers,
    )
    assert success_semen.status_code == 201
    assert success_semen.json()["semen_code"] == "HOLSTEIN-BRAC-99"


@pytest.mark.asyncio
async def test_cow_acquisition_rules(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}

    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Shed X", "housing_type": "tie_stall", "capacity": 10},
        headers=auth_headers,
    )
    wh_id = wh_resp.json()["warehouse_id"]

    supp_resp = await client.post(
        "/api/v1/herd/suppliers",
        json={"name": "Rahim Dairy", "supplier_type": "dairy_farm"},
        headers=auth_headers,
    )
    supp_id = supp_resp.json()["supplier_id"]

    # Fails if born on farm has supplier_id
    resp_invalid_born = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "INVALID-BORN-01",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "supplier_id": supp_id,
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert resp_invalid_born.status_code == 422


@pytest.mark.asyncio
async def test_purchase_evaluation_to_cow_conversion(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}

    # 1. Warehouse & Supplier
    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Shed Evaluation", "housing_type": "shed", "capacity": 15},
        headers=auth_headers,
    )
    wh_id = wh_resp.json()["warehouse_id"]

    supp_resp = await client.post(
        "/api/v1/herd/suppliers",
        json={"name": "Kader Bepari", "supplier_type": "individual"},
        headers=auth_headers,
    )
    supp_id = supp_resp.json()["supplier_id"]

    # 2. Add Market Price
    mp_resp = await client.post(
        "/api/v1/evaluations/market-prices",
        json={"price_date": str(date.today()), "price_per_kg_net": 650.0, "source": "Hazaribagh"},
        headers=auth_headers,
    )
    assert mp_resp.status_code == 201
    mp_id = mp_resp.json()["market_price_id"]

    # 3. Create purchase evaluation
    eval_resp = await client.post(
        "/api/v1/evaluations",
        json={
            "evaluation_date": str(date.today()),
            "supplier_id": supp_id,
            "live_weight_kg": 450.0,
            "growth_potential": "good",
            "offered_price": 160000.0,
            "market_price_id": mp_id,
            "decision": "pending",
        },
        headers=auth_headers,
    )
    assert eval_resp.status_code == 201
    eval_data = eval_resp.json()
    eval_id = eval_data["evaluation_id"]
    assert eval_data["is_profitable"] is True

    # 4. Convert evaluation to cow
    conv_resp = await client.post(
        f"/api/v1/evaluations/{eval_id}/convert-to-cow",
        json={
            "tag_number": "BOUGHT-EVAL-01",
            "sex": "male",
            "category": "bull",
            "warehouse_id": wh_id,
        },
        headers=auth_headers,
    )
    assert conv_resp.status_code == 201
    cow_res = conv_resp.json()
    assert cow_res["current_tag_number"] == "BOUGHT-EVAL-01"
    assert cow_res["status"] == "active"
    assert Decimal(cow_res["purchase_price"]) == Decimal("160000.00")


@pytest.mark.asyncio
async def test_dashboard_and_reports_flow(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}

    # 1. Dashboard on empty/fresh database returns valid structured response
    dash_resp = await client.get("/api/v1/reports/dashboard", headers=auth_headers)
    assert dash_resp.status_code == 200
    dash = dash_resp.json()
    assert "total_cows" in dash
    assert "milk_today_liters" in dash
    assert "month_total_expenses" in dash
    assert "alerts" in dash

    # 2. Profitability report returns valid structured response
    today_str = str(date.today())
    prof_resp = await client.get(
        f"/api/v1/reports/profitability?start_date={today_str}&end_date={today_str}",
        headers=auth_headers,
    )
    assert prof_resp.status_code == 200
    prof = prof_resp.json()
    assert "total_invoiced_revenue" in prof
    assert "total_costs" in prof
    assert "accrual_net_profit" in prof
    assert "cash_net_margin" in prof


@pytest.mark.asyncio
async def test_error_handler_cors_and_json(client: AsyncClient):
    # Test unhandled server error returning JSON and CORS headers
    resp = await client.get(
        "/api/v1/herd/cows/not-a-valid-uuid",
        headers={
            "Origin": "https://giggling-cows.vercel.app",
            "Authorization": "Bearer dev-user:admin",
        },
    )
    # Validation errors return 422 JSON with CORS headers
    assert resp.status_code == 422
    assert "application/json" in resp.headers.get("content-type", "")
    assert resp.headers.get("access-control-allow-origin") == "https://giggling-cows.vercel.app"


@pytest.mark.asyncio
async def test_cow_profile_details_weights_tags_moves_and_offspring(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}

    wh1 = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Profile Shed 1", "housing_type": "tie_stall", "capacity": 20},
            headers=auth_headers,
        )
    ).json()["warehouse_id"]
    wh2 = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Profile Shed 2", "housing_type": "pen", "capacity": 10},
            headers=auth_headers,
        )
    ).json()["warehouse_id"]

    dam_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "PROF-DAM-01",
            "sex": "female",
            "category": "dairy",
            "breed": "friesian",
            "acquisition_type": "bought_from_bazar",
            "acquisition_date": "2026-01-10",
            "warehouse_id": wh1,
            "status": "active",
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert dam_resp.status_code == 201
    dam_id = dam_resp.json()["cow_id"]

    # Create offspring linked to dam
    calf_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "PROF-CALF-01",
            "sex": "female",
            "category": "calf",
            "breed": "friesian",
            "birth_date": "2026-05-01",
            "acquisition_type": "born_on_farm",
            "acquisition_date": "2026-05-01",
            "dam_id": dam_id,
            "warehouse_id": wh1,
            "status": "active",
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert calf_resp.status_code == 201
    calf_id = calf_resp.json()["cow_id"]

    # Moving to the same warehouse must return 400
    same_move = await client.post(
        f"/api/v1/herd/cows/{dam_id}/move",
        json={"warehouse_id": wh1, "moved_in_date": "2026-06-01", "reason": "No-op"},
        headers=auth_headers,
    )
    assert same_move.status_code == 400

    # Moving to wh2 succeeds and sorts newest-first
    ok_move = await client.post(
        f"/api/v1/herd/cows/{dam_id}/move",
        json={"warehouse_id": wh2, "moved_in_date": "2026-06-01", "reason": "Isolation"},
        headers=auth_headers,
    )
    assert ok_move.status_code == 200
    assert ok_move.json()["warehouse_id"] == wh2
    assert ok_move.json()["warehouse_history"][0]["warehouse_id"] == wh2
    assert ok_move.json()["warehouse_history"][1]["moved_out_date"] == "2026-06-01"

    # Log two weights, then archive the newer one -> latest_weight_kg must fall back to active weight
    w1 = (
        await client.post(
            f"/api/v1/herd/cows/{dam_id}/weight",
            json={"weigh_date": "2026-05-01", "weight_kg": 440.0},
            headers=auth_headers,
        )
    ).json()
    w2 = (
        await client.post(
            f"/api/v1/herd/cows/{dam_id}/weight",
            json={"weigh_date": "2026-06-01", "weight_kg": 465.0},
            headers=auth_headers,
        )
    ).json()
    assert Decimal(w2["weight_kg"]) == Decimal("465.00")

    arch_w2 = await client.patch(
        f"/api/v1/herd/cows/{dam_id}/weight/{w2['weight_id']}",
        json={"is_archived": True},
        headers=auth_headers,
    )
    assert arch_w2.status_code == 200

    detail_after_archive = (await client.get(f"/api/v1/herd/cows/{dam_id}", headers=auth_headers)).json()
    assert Decimal(detail_after_archive["latest_weight_kg"]) == Decimal("440.00")
    assert detail_after_archive["weight_records"][0]["weight_id"] == w2["weight_id"]
    assert detail_after_archive["offspring"][0]["cow_id"] == calf_id

    # Tag history endpoint should be removed; updating tag directly on PATCH works and enforces uniqueness
    removed_tags_endpoint = await client.post(
        f"/api/v1/herd/cows/{dam_id}/tags",
        json={"tag_number": "PROF-DAM-02", "assigned_date": "2026-06-10"},
        headers=auth_headers,
    )
    assert removed_tags_endpoint.status_code in (404, 405)

    dup_tag = await client.patch(
        f"/api/v1/herd/cows/{dam_id}",
        json={"current_tag_number": "PROF-CALF-01"},
        headers=auth_headers,
    )
    assert dup_tag.status_code == 400

    new_tag = await client.patch(
        f"/api/v1/herd/cows/{dam_id}",
        json={
            "current_tag_number": "PROF-DAM-02",
            "color": "Black and white",
            "marking": "White star on forehead",
        },
        headers=auth_headers,
    )
    assert new_tag.status_code == 200
    new_tag_data = new_tag.json()
    assert new_tag_data["current_tag_number"] == "PROF-DAM-02"
    assert new_tag_data["color"] == "Black and white"
    assert new_tag_data["marking"] == "White star on forehead"

    # Self-parent guard on PATCH
    self_parent = await client.patch(
        f"/api/v1/herd/cows/{calf_id}",
        json={"dam_id": calf_id},
        headers=auth_headers,
    )
    assert self_parent.status_code == 400


@pytest.mark.asyncio
async def test_cow_profile_picture_color_marking_and_sale_record(client: AsyncClient, monkeypatch):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}
    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Profile Shed", "housing_type": "shed", "capacity": 10},
        headers=auth_headers,
    )
    assert wh_resp.status_code == 201
    wh_id = wh_resp.json()["warehouse_id"]

    # Create cow with color and marking
    cow_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "PIC-001",
            "sex": "female",
            "category": "dairy",
            "color": "Reddish brown",
            "marking": "White patch on left flank",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(date.today()),
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert cow_resp.status_code == 201
    cow_data = cow_resp.json()
    cow_id = cow_data["cow_id"]
    assert cow_data["color"] == "Reddish brown"
    assert cow_data["marking"] == "White patch on left flank"

    # Mock Supabase Storage upload/delete
    stored_objects = {}
    deleted_urls = []

    async def fake_upload(farm_id, cow_id, data, content_type, ext, previous_url=None):
        url = (
            "https://example.supabase.co/storage/v1/object/public/"
            f"cow-profiles/{farm_id}/{cow_id}/123{ext}"
        )
        stored_objects[url] = data
        return url

    async def fake_delete(previous_url):
        if previous_url:
            deleted_urls.append(previous_url)
            stored_objects.pop(previous_url, None)

    async def fake_fetch(public_url):
        if public_url in stored_objects:
            return stored_objects[public_url], "image/png"
        raise AssertionError(f"Unexpected fetch for {public_url}")

    monkeypatch.setattr("app.api.v1.endpoints.cows.upload_profile_picture_to_storage", fake_upload)
    monkeypatch.setattr("app.api.v1.endpoints.cows.delete_profile_picture_from_storage", fake_delete)
    monkeypatch.setattr("app.api.v1.endpoints.cows.fetch_profile_picture_from_storage", fake_fetch)

    # Upload profile picture
    tiny_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    upload_resp = await client.post(
        f"/api/v1/herd/cows/{cow_id}/profile-picture",
        files={"file": ("cow.png", tiny_png, "image/png")},
        headers=auth_headers,
    )
    assert upload_resp.status_code == 200
    expected_url = (
        "https://example.supabase.co/storage/v1/object/public/"
        f"cow-profiles/00000000-0000-0000-0000-000000000001/{cow_id}/123.png"
    )
    assert upload_resp.json()["profile_picture_url"] == expected_url
    assert stored_objects[expected_url] == tiny_png

    # Fetch profile picture via backend proxy endpoint
    pic_resp = await client.get(
        f"/api/v1/herd/cows/{cow_id}/profile-picture",
        headers=auth_headers,
    )
    assert pic_resp.status_code == 200
    assert pic_resp.content == tiny_png

    # Delete profile picture
    del_resp = await client.delete(
        f"/api/v1/herd/cows/{cow_id}/profile-picture",
        headers=auth_headers,
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["profile_picture_url"] is None
    assert deleted_urls == [expected_url]

    # Mark cow sold directly with buyer details
    sold_resp = await client.patch(
        f"/api/v1/herd/cows/{cow_id}",
        json={
            "status": "sold",
            "sold_date": str(date.today()),
            "sale_price": 145000,
            "buyer_name": "Rahim Uddin",
            "buyer_phone": "01812345678",
            "buyer_address": "Savar Dairy Market",
            "sale_notes": "Paid in full",
        },
        headers=auth_headers,
    )
    assert sold_resp.status_code == 200
    sold_data = sold_resp.json()
    assert sold_data["status"] == "sold"
    assert sold_data["sale_record"]["buyer_name"] == "Rahim Uddin"
    assert sold_data["sale_record"]["buyer_phone"] == "01812345678"
    assert sold_data["sale_record"]["buyer_address"] == "Savar Dairy Market"
    assert Decimal(sold_data["sale_record"]["sale_price"]) == Decimal("145000.00")


@pytest.mark.asyncio
async def test_qa_audit_p0_p1_invariants(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()
    month_start = today.replace(day=1)

    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "QA Audit Shed", "housing_type": "shed", "capacity": 10},
        headers=auth_headers,
    )
    wh_id = wh_resp.json()["warehouse_id"]

    # 1. Cow date & price invariants (#6)
    bad_dates = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "QA-BAD-DATE",
            "sex": "female",
            "category": "heifer",
            "birth_date": "2025-12-21",
            "acquisition_type": "bought_from_bazar",
            "acquisition_date": "2025-12-12",
            "purchase_price": 50000,
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert bad_dates.status_code == 422

    born_cow_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "QA-208",
            "sex": "female",
            "category": "heifer",
            "birth_date": "2022-12-21",
            "acquisition_type": "born_on_farm",
            "acquisition_date": "2022-12-12",
            "purchase_price": 99999,
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert born_cow_resp.status_code == 201
    born_cow = born_cow_resp.json()
    cow_id = born_cow["cow_id"]
    assert Decimal(born_cow["purchase_price"]) == Decimal("0.00")
    assert born_cow["acquisition_date"] == "2022-12-21"

    # Future weigh_date must be rejected
    future_wt = await client.post(
        f"/api/v1/herd/cows/{cow_id}/weight",
        json={"weigh_date": str(today + timedelta(days=1)), "weight_kg": 400},
        headers=auth_headers,
    )
    assert future_wt.status_code == 422

    # 2. Pregnancy calving alert state machine & sidebar alert domain split (#3, #4)
    preg_resp = await client.post(
        "/api/v1/health/pregnancy",
        json={
            "cow_id": cow_id,
            "report_date": str(today - timedelta(days=30)),
            "status": "suspected",
            "expected_calving_date": str(today - timedelta(days=5)),
        },
        headers=auth_headers,
    )
    assert preg_resp.status_code == 201
    preg_id = preg_resp.json()["pregnancy_id"]

    dash_before = (await client.get("/api/v1/reports/dashboard", headers=auth_headers)).json()
    assert dash_before["breeding_alert_count"] == 1
    assert dash_before["health_alert_count"] == 0

    # Setting actual_calving_date auto-transitions status -> calved and clears alert
    calved_patch = await client.patch(
        f"/api/v1/health/pregnancy/{preg_id}",
        json={"actual_calving_date": str(today - timedelta(days=2))},
        headers=auth_headers,
    )
    assert calved_patch.status_code == 200
    assert calved_patch.json()["status"] == "calved"

    dash_after = (await client.get("/api/v1/reports/dashboard", headers=auth_headers)).json()
    assert dash_after["breeding_alert_count"] == 0
    assert all(a["id"] != preg_id for a in dash_after["alerts"])

    # 3. Discounted invoice revenue & receivables reconciliation (#1)
    cust = (
        await client.post(
            "/api/v1/sales/customers",
            json={"name": "QA Buyer", "customer_type": "wholesaler"},
            headers=auth_headers,
        )
    ).json()
    inv = (
        await client.post(
            "/api/v1/sales/invoices",
            json={
                "customer_id": cust["customer_id"],
                "invoice_date": str(today),
                "discount": 100.0,
                "lines": [
                    {
                        "item_type": "milk",
                        "description": "Bulk milk",
                        "quantity": 1000.0,
                        "unit_price": 120.0,
                    }
                ],
            },
            headers=auth_headers,
        )
    ).json()
    inv_id = inv["invoice_id"]
    await client.patch(
        f"/api/v1/sales/invoices/{inv_id}/status",
        json={"status": "issued"},
        headers=auth_headers,
    )
    await client.post(
        f"/api/v1/sales/invoices/{inv_id}/payments",
        json={"payment_date": str(today), "amount": 119900.0, "payment_method": "cash"},
        headers=auth_headers,
    )

    dash_fin = (await client.get("/api/v1/reports/dashboard", headers=auth_headers)).json()
    prof_fin = (
        await client.get(
            f"/api/v1/reports/profitability?start_date={month_start}&end_date={today}",
            headers=auth_headers,
        )
    ).json()
    assert Decimal(dash_fin["month_invoiced_revenue"]) == Decimal("119900.00")
    assert Decimal(dash_fin["total_unpaid_receivables"]) == Decimal("0.00")
    assert Decimal(prof_fin["total_invoiced_revenue"]) == Decimal("119900.00")
    assert Decimal(prof_fin["cash_collected"]) == Decimal("119900.00")
    assert Decimal(prof_fin["receivables_uncollected"]) == Decimal("0.00")


async def test_cow_detail_read_with_legacy_future_weight(client: AsyncClient, db_session: AsyncSession):
    today = date.today()
    auth_headers = {"Authorization": "Bearer dev-user:admin"}

    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Legacy Barn", "capacity": 20},
        headers=auth_headers,
    )
    wh_id = wh_resp.json()["warehouse_id"]
    groups = (await client.get("/api/v1/herd/cow-weight-groups", headers=auth_headers)).json()
    wg_id = groups[0]["weight_group_id"]

    cow_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "LEGACY-999",
            "sex": "female",
            "category": "dairy",
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(today),
            "warehouse_id": wh_id,
            "weight_group_id": wg_id,
        },
        headers=auth_headers,
    )
    assert cow_resp.status_code == 201
    cow_id = cow_resp.json()["cow_id"]

    from app.models.herd import WeightRecord

    future_record = WeightRecord(
        cow_id=uuid.UUID(cow_id),
        weigh_date=today + timedelta(days=5),
        weight_kg=Decimal("450.00"),
        created_by=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        farm_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
    )
    db_session.add(future_record)
    await db_session.commit()

    # Reading cow profile must succeed without ValidationError or 500
    resp = await client.get(f"/api/v1/herd/cows/{cow_id}", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["weight_records"]) == 1
    assert Decimal(data["weight_records"][0]["weight_kg"]) == Decimal("450.00")


@pytest.mark.asyncio
async def test_cow_category_cow_type_milking_dam_and_days_on_farm(client: AsyncClient):
    auth_headers = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh_resp = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Features Barn", "capacity": 20},
        headers=auth_headers,
    )
    wh_id = wh_resp.json()["warehouse_id"]

    supp_resp = await client.post(
        "/api/v1/herd/suppliers",
        json={"name": "Bazar Cattle Supplier", "supplier_type": "individual"},
        headers=auth_headers,
    )
    supp_id = supp_resp.json()["supplier_id"]

    # 1. Dam cow: female, dairy, Cow, milking=True
    dam_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "DAM-MILK-101",
            "sex": "female",
            "category": "dairy",
            "cow_type": "Cow",
            "gives_milk": True,
            "acquisition_type": "born_on_farm",
            "acquisition_date": str(today - timedelta(days=60)),
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert dam_resp.status_code == 201
    dam_data = dam_resp.json()
    dam_id = dam_data["cow_id"]
    assert dam_data["category"] == "dairy"
    assert dam_data["cow_type"] == "Cow"
    assert dam_data["gives_milk"] is True
    assert dam_data["days_on_farm"] == 60

    # 2. Purchased cow with dam_id (even though not born on farm!), cow_type=Bull Calf, male
    calf_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "PURCHASED-CALF-01",
            "sex": "male",
            "category": "beef",
            "cow_type": "Bull Calf",
            "gives_milk": True,  # male must reset gives_milk to False
            "acquisition_type": "bought_from_supplier",
            "acquisition_date": str(today - timedelta(days=25)),
            "purchase_price": 45000.0,
            "supplier_id": supp_id,
            "dam_id": dam_id,  # Optional dam_id on purchased cow!
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert calf_resp.status_code == 201
    calf_data = calf_resp.json()
    assert calf_data["category"] == "beef"
    assert calf_data["cow_type"] == "Bull Calf"
    assert calf_data["dam_id"] == dam_id
    assert calf_data["gives_milk"] is False  # Male cannot be milking
    assert calf_data["days_on_farm"] == 25

    # 3. Duel-purpose female cow with days_on_farm calculation
    duel_resp = await client.post(
        "/api/v1/herd/cows",
        json={
            "current_tag_number": "DUEL-COW-02",
            "sex": "female",
            "category": "duel-purpose",
            "cow_type": "Heifer",
            "gives_milk": True,
            "acquisition_type": "bought_from_bazar",
            "acquisition_date": str(today - timedelta(days=15)),
            "purchase_price": 80000.0,
            "supplier_id": supp_id,
            "warehouse_id": wh_id,
            "initial_weight_kg": 420.0,
        },
        headers=auth_headers,
    )
    assert duel_resp.status_code == 201
    duel_data = duel_resp.json()
    assert duel_data["category"] == "duel-purpose"
    assert duel_data["cow_type"] == "Heifer"
    assert duel_data["gives_milk"] is True
    assert duel_data["days_on_farm"] == 15

    # 4. Update purchased cow with dam_id
    patch_resp = await client.patch(
        f"/api/v1/herd/cows/{duel_data['cow_id']}",
        json={"dam_id": dam_id, "cow_type": "Cow"},
        headers=auth_headers,
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["dam_id"] == dam_id
    assert patch_resp.json()["cow_type"] == "Cow"


@pytest.mark.asyncio
async def test_breeding_pregnancy_calving_and_lineage_architecture(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:admin"}
    today = date.today()

    wh = (
        await client.post(
            "/api/v1/herd/warehouses",
            json={"name": "Breeding Shed", "housing_type": "shed", "capacity": 20},
            headers=auth,
        )
    ).json()
    wh_id = wh["warehouse_id"]

    # Create dam cow
    dam = (
        await client.post(
            "/api/v1/herd/cows",
            json={
                "current_tag_number": "BREED-DAM-208",
                "sex": "female",
                "category": "dairy",
                "cow_type": "Cow",
                "breed": "friesian",
                "acquisition_type": "born_on_farm",
                "acquisition_date": str(today - timedelta(days=900)),
                "birth_date": str(today - timedelta(days=900)),
                "warehouse_id": wh_id,
                "initial_weight_kg": 420.0,
            },
            headers=auth,
        )
    ).json()
    dam_id = dam["cow_id"]

    # 1. Create external AI sire in Sire Registry
    sire_resp = await client.post(
        "/api/v1/health/sires",
        json={
            "source_type": "external_semen",
            "bull_name": "Raja HF",
            "semen_code": "TEST-SEM-001",
            "provider": "BRAC AI",
            "breed": "friesian",
        },
        headers=auth,
    )
    assert sire_resp.status_code == 201
    sire_reg_id = sire_resp.json()["sire_id"]

    # 2. Log first breeding (Day -85) and then a repeat breeding (Day -60) -> first auto-fails
    b1 = (
        await client.post(
            "/api/v1/health/breeding",
            json={
                "cow_id": dam_id,
                "seed_date": str(today - timedelta(days=85)),
                "method": "artificial_insemination",
                "sire_registry_id": sire_reg_id,
                "cost": 1500,
            },
            headers=auth,
        )
    ).json()
    b2 = (
        await client.post(
            "/api/v1/health/breeding",
            json={
                "cow_id": dam_id,
                "seed_date": str(today - timedelta(days=60)),
                "method": "artificial_insemination",
                "sire_registry_id": sire_reg_id,
                "cost": 1800,
            },
            headers=auth,
        )
    ).json()
    assert b2["sire_registry_id"] == sire_reg_id

    breedings_after_repeat = (
        await client.get(f"/api/v1/health/breeding?cow_id={dam_id}", headers=auth)
    ).json()
    b1_after = next(b for b in breedings_after_repeat if b["breeding_id"] == b1["breeding_id"])
    assert b1_after["outcome"] == "failed"

    # 3. Log Day-30 Suspected check, then Day-60 Confirmed check -> both attach to SAME Pregnancy episode
    chk1 = (
        await client.post(
            "/api/v1/health/pregnancy",
            json={
                "cow_id": dam_id,
                "report_date": str(today - timedelta(days=30)),
                "status": "suspected",
                "notes": "Early ultrasound",
            },
            headers=auth,
        )
    ).json()
    assert chk1["episode_id"] is not None
    assert chk1["breeding_id"] == b2["breeding_id"]

    chk2 = (
        await client.post(
            "/api/v1/health/pregnancy",
            json={
                "cow_id": dam_id,
                "report_date": str(today - timedelta(days=5)),
                "status": "confirmed",
            },
            headers=auth,
        )
    ).json()
    assert chk2["episode_id"] == chk1["episode_id"]
    assert chk2["expected_calving_date"] == str((today - timedelta(days=60)) + timedelta(days=283))

    # Confirm breeding b2 auto-updated to successful!
    breedings_after_confirm = (
        await client.get(f"/api/v1/health/breeding?cow_id={dam_id}", headers=auth)
    ).json()
    b2_after = next(b for b in breedings_after_confirm if b["breeding_id"] == b2["breeding_id"])
    assert b2_after["outcome"] == "successful"

    # 4. Atomic calving with twins!
    calve_resp = await client.post(
        f"/api/v1/health/pregnancies/{chk1['episode_id']}/calve",
        json={
            "calving_date": str(today),
            "calving_ease": "assisted",
            "live_count": 2,
            "stillborn_count": 0,
            "notes": "Healthy twins",
            "calves": [
                {
                    "current_tag_number": "TWIN-208-A",
                    "sex": "female",
                    "category": "dairy",
                    "breed": "friesian",
                    "birth_weight_kg": 31.5,
                    "warehouse_id": wh_id,
                },
                {
                    "current_tag_number": "TWIN-208-B",
                    "sex": "male",
                    "category": "beef",
                    "breed": "friesian",
                    "birth_weight_kg": 33.0,
                    "warehouse_id": wh_id,
                },
            ],
        },
        headers=auth,
    )
    assert calve_resp.status_code == 201
    calv_data = calve_resp.json()
    assert len(calv_data["calves"]) == 2
    twin_a_id = calv_data["calves"][0]["cow_id"]

    # 5. Verify Dam shows both offspring & VWP, and Twin A shows derived origin_context & littermate
    dam_detail = (await client.get(f"/api/v1/herd/cows/{dam_id}", headers=auth)).json()
    assert len(dam_detail["offspring"]) == 2
    assert dam_detail["reproductive_summary"]["state"] == "vwp"

    twin_detail = (await client.get(f"/api/v1/herd/cows/{twin_a_id}", headers=auth)).json()
    assert twin_detail["origin_context"]["calving_ease"] == "assisted"
    assert twin_detail["origin_context"]["conception_method"] == "artificial_insemination"
    assert twin_detail["origin_context"]["gestation_days"] == 60
    assert len(twin_detail["origin_context"]["littermates"]) == 1
    assert twin_detail["origin_context"]["littermates"][0]["current_tag_number"] == "TWIN-208-B"
    assert sire_reg_id in twin_detail["pedigree"]["related_sire_ids"]

    # 6. Verify Breeding Summary KPIs
    summary = (await client.get("/api/v1/health/breeding/summary", headers=auth)).json()
    assert summary["conception_rate_pct"] == 50.0
    assert summary["avg_services_per_conception"] == 2.0






