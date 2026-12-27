import uuid
from datetime import date

import pytest
import jwt
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.database import tenant_farm_id
from app.models import Cow, Customer, Farm, SimpleCow, Warehouse
from app.models.tenant import FarmMembership


def signed_token(subject: uuid.UUID, **claims) -> str:
    return jwt.encode(
        {"sub": str(subject), "aud": "authenticated", **claims},
        settings.SUPABASE_JWT_SECRET,
        algorithm=settings.SUPABASE_JWT_ALGORITHM,
    )


@pytest.mark.asyncio
async def test_orm_queries_and_writes_are_scoped_by_farm(db_session):
    farm_a_id = uuid.uuid4()
    farm_b_id = uuid.uuid4()
    db_session.add_all([
        Farm(farm_id=farm_a_id, name="Farm A", timezone="UTC", currency="BDT"),
        Farm(farm_id=farm_b_id, name="Farm B", timezone="UTC", currency="BDT"),
    ])
    await db_session.flush()
    for farm_id, name in ((farm_a_id, "Customer A"), (farm_b_id, "Customer B")):
        token = tenant_farm_id.set(farm_id)
        try:
            db_session.add(
                Customer(
                    customer_id=uuid.uuid4(),
                    name=name,
                    customer_type="individual",
                )
            )
            await db_session.flush()
        finally:
            tenant_farm_id.reset(token)

    token = tenant_farm_id.set(farm_a_id)
    try:
        db_session.info["tenant_farm_id"] = farm_a_id
        customers = (await db_session.execute(select(Customer))).scalars().all()
        assert [customer.name for customer in customers] == ["Customer A"]

        foreign = (
            await db_session.execute(
                select(Customer).where(Customer.name == "Customer B")
            )
        ).scalar_one_or_none()
        assert foreign is None

        from sqlalchemy import delete, update

        await db_session.execute(
            update(Customer).values(name="Changed through bulk update")
        )
        assert (
            await db_session.execute(
                select(Customer).where(Customer.name == "Customer B")
            )
        ).scalar_one_or_none() is None
        await db_session.execute(delete(Customer))
        assert (
            await db_session.execute(
                select(Customer).where(Customer.name == "Customer B")
            )
        ).scalar_one_or_none() is None

        new_customer = Customer(
            customer_id=uuid.uuid4(),
            name="Customer A 2",
            customer_type="individual",
        )
        db_session.add(new_customer)
        await db_session.flush()
        assert new_customer.farm_id == farm_a_id
    finally:
        db_session.info.pop("tenant_farm_id", None)
        tenant_farm_id.reset(token)


@pytest.mark.asyncio
async def test_two_farm_api_and_report_isolation(client, db_session):
    farm_a_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    farm_b_id = uuid.uuid4()
    user_b_id = uuid.UUID("00000000-0000-0000-0000-000000000002")
    farm_b = Farm(
        farm_id=farm_b_id,
        name="Farm B",
        timezone="UTC",
        currency="BDT",
    )
    membership = await db_session.scalar(
        select(FarmMembership).where(
            FarmMembership.user_subject == str(user_b_id)
        )
    )
    assert membership is not None
    membership.farm_id = farm_b_id
    db_session.add(farm_b)
    await db_session.flush()

    cow_ids: dict[uuid.UUID, uuid.UUID] = {}
    simple_cow_b_id = uuid.uuid4()
    for farm_id, tag in ((farm_a_id, "A-001"), (farm_b_id, "B-001")):
        token = tenant_farm_id.set(farm_id)
        try:
            warehouse = Warehouse(
                name=f"{tag} shed",
                housing_type="shed",
                capacity=10,
            )
            db_session.add(warehouse)
            await db_session.flush()
            cow = Cow(
                current_tag_number=tag,
                sex="female",
                category="dairy",
                acquisition_type="born_on_farm",
                acquisition_date=date.today(),
                warehouse_id=warehouse.warehouse_id,
                status="active",
            )
            db_session.add(cow)
            if farm_id == farm_b_id:
                simple_cow = SimpleCow(simple_cow_id=simple_cow_b_id, notes="Farm B only")
                db_session.add(simple_cow)
            await db_session.flush()
            cow_ids[farm_id] = cow.cow_id
        finally:
            tenant_farm_id.reset(token)
    await db_session.commit()
    db_session.expunge_all()

    auth = {"Authorization": "Bearer dev-user:admin"}
    cow_list = await client.get("/api/v1/herd/cows", headers=auth)
    assert cow_list.status_code == 200
    assert [cow["current_tag_number"] for cow in cow_list.json()] == ["A-001"]

    foreign_detail = await client.get(
        f"/api/v1/herd/cows/{cow_ids[farm_b_id]}",
        headers=auth,
    )
    assert foreign_detail.status_code == 404
    foreign_update = await client.patch(
        f"/api/v1/herd/cows/{cow_ids[farm_b_id]}",
        json={"notes": "cross-farm edit"},
        headers=auth,
    )
    assert foreign_update.status_code == 404
    foreign_delete = await client.delete(
        f"/api/v1/simple-cows/{simple_cow_b_id}",
        headers=auth,
    )
    assert foreign_delete.status_code == 404

    report = await client.get("/api/v1/reports/dashboard", headers=auth)
    assert report.status_code == 200
    assert report.json()["total_cows"] == 1

    farm_b_auth = {"Authorization": "Bearer dev-user:data_entry"}
    farm_b_list = await client.get("/api/v1/herd/cows", headers=farm_b_auth)
    assert farm_b_list.status_code == 200
    assert [cow["current_tag_number"] for cow in farm_b_list.json()] == ["B-001"]


@pytest.mark.asyncio
async def test_membership_role_overrides_jwt_metadata_and_missing_membership_fails_closed(
    client,
    db_session,
):
    data_entry_id = uuid.UUID("00000000-0000-0000-0000-000000000002")
    forged_owner_token = signed_token(
        data_entry_id,
        role="owner",
        user_metadata={"role": "owner"},
        app_metadata={"role": "admin"},
    )
    denied = await client.post(
        "/api/v1/herd/warehouses",
        json={"name": "Not allowed", "capacity": 10},
        headers={"Authorization": f"Bearer {forged_owner_token}"},
    )
    assert denied.status_code == 403

    unassigned_id = uuid.uuid4()
    no_membership = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {signed_token(unassigned_id)}"},
    )
    assert no_membership.status_code == 403
    membership_count = await db_session.scalar(
        select(func.count()).select_from(FarmMembership)
    )
    assert membership_count == 3

    no_token = await client.get("/api/v1/auth/me")
    assert no_token.status_code == 401


@pytest.mark.asyncio
async def test_cross_farm_warehouse_reference_is_rejected(db_session):
    farm_a_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    farm_b_id = uuid.uuid4()
    db_session.add(
        Farm(
            farm_id=farm_b_id,
            name="Farm B",
            timezone="UTC",
            currency="BDT",
        )
    )
    token = tenant_farm_id.set(farm_a_id)
    try:
        warehouse = Warehouse(name="Farm A shed", housing_type="shed", capacity=5)
        db_session.add(warehouse)
        await db_session.flush()
    finally:
        tenant_farm_id.reset(token)

    token = tenant_farm_id.set(farm_b_id)
    try:
        db_session.add(
            Cow(
                current_tag_number="B-FOREIGN",
                sex="female",
                category="dairy",
                acquisition_type="born_on_farm",
                acquisition_date=date.today(),
                warehouse_id=warehouse.warehouse_id,
                status="active",
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.flush()
    finally:
        tenant_farm_id.reset(token)
        await db_session.rollback()
