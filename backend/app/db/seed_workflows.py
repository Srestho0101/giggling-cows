import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from sqlalchemy import select

from app.api.v1.endpoints.feeding import confirm_daily_feeding, get_daily_feeding_plan
from app.core.database import async_session_maker
from app.core.security import AuthUser
from app.db.seed import seed_sample_data
from app.models.feeding import (
    ExpenseCategory,
    FeedStockEntry,
    FeedStockMovement,
    FeedType,
    RationRule,
)
from app.models.health import BreedingRecord, Pregnancy, PregnancyReport
from app.models.herd import Cow, CowWeightGroup, Supplier, Warehouse, WeightRecord
from app.models.labor import SalaryPayment, Worker, WorkerAdvance
from app.models.sales import (
    Customer,
    MilkProduction,
    MilkProductionBatch,
    SalesInvoice,
    SalesInvoiceLine,
)
from app.schemas.feeding import FeedingConfirmationCreate, FeedingConfirmationItem
from app.schemas.health import CalvingCalfCreate, CalvingRequest
from app.services.breeding_service import record_calving_for_pregnancy
from app.services.weight_group_service import find_weight_group_for_weight
from app.services.tenant_setup import ensure_default_farm_context

DEMO_CALF_TAG = "GC-WF-001"
DEMO_USER = AuthUser(
    id=UUID("00000000-0000-0000-0000-000000000001"),
    email="admin@cowfarm.local",
)


async def seed_workflows() -> None:
    await seed_sample_data()
    today = date.today()

    async with async_session_maker() as session:
        await ensure_default_farm_context(session)
        existing_calf = (
            await session.execute(
                select(Cow)
                .where(Cow.current_tag_number == DEMO_CALF_TAG)
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing_calf:
            print("Current workflow demo data already exists; skipping.")
            return

        cows = {
            cow.current_tag_number: cow
            for cow in (
                await session.execute(select(Cow).where(Cow.status == "active", Cow.is_archived == False))
            ).scalars()
        }
        groups = list(
            (
                await session.execute(
                    select(CowWeightGroup)
                    .where(CowWeightGroup.is_active == True, CowWeightGroup.is_archived == False)
                    .order_by(CowWeightGroup.sort_order)
                )
            ).scalars()
        )
        latest_weights = (
            await session.execute(
                select(WeightRecord)
                .where(WeightRecord.is_archived == False)
                .order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc())
            )
        ).scalars()
        weight_by_cow = {}
        for weight in latest_weights:
            weight_by_cow.setdefault(weight.cow_id, weight)

        for cow in cows.values():
            latest = weight_by_cow.get(cow.cow_id)
            if latest:
                group = await find_weight_group_for_weight(session, latest.weight_kg)
                if group:
                    cow.weight_group_id = group.weight_group_id
                    cow.weight_recorded_at = cow.weight_recorded_at or latest.weigh_date
            if cow.current_tag_number in {"GC-001", "GC-002", "GC-003", "GC-004"}:
                cow.gives_milk = True
                cow.milking_sessions = ["morning", "evening"]
            elif not cow.gives_milk:
                cow.milking_sessions = []

        unassigned = [cow.current_tag_number for cow in cows.values() if cow.weight_group_id is None]
        if unassigned:
            raise RuntimeError(
                "Assign weights to all active cows before seeding feeding workflows: "
                + ", ".join(sorted(unassigned))
            )

        categories = {
            category.name: category
            for category in (await session.execute(select(ExpenseCategory))).scalars()
        }
        suppliers = {
            supplier.name: supplier
            for supplier in (await session.execute(select(Supplier))).scalars()
        }
        warehouses = {
            warehouse.name: warehouse
            for warehouse in (await session.execute(select(Warehouse))).scalars()
        }
        calf_shed = next(warehouse for warehouse in warehouses.values() if "Calf" in warehouse.name)
        feed_specs = {
            "Concentrated Feed": ("Concentrated Feed", "দানাদার খাদ্য", "concentrate", "89.00", "55.00", "2.000"),
            "Green Grass": ("Green Grass", "কাঁচা ঘাস", "roughage", "22.00", "5.50", "8.000"),
            "Wheat Bran": ("Concentrated Feed", "গমের ভুসি", "concentrate", "88.00", "32.00", "2.000"),
            "Corn Silage": ("Green Grass", "ভুট্টার সাইলেজ", "roughage", "35.00", "8.00", "8.000"),
        }
        feeds = {
            feed.name: feed
            for feed in (await session.execute(select(FeedType))).scalars()
        }
        for name, (category_name, name_bn, feed_category, dm_pct, unit_cost, reorder_level) in feed_specs.items():
            feed = feeds.get(name)
            if feed is None:
                category = categories[category_name]
                feed = FeedType(
                    category_id=category.category_id,
                    name=name,
                    name_bn=name_bn,
                    unit="kg",
                    unit_cost=Decimal(unit_cost),
                )
                session.add(feed)
                feeds[name] = feed
            feed.feed_category = feed.feed_category or feed_category
            feed.dry_matter_pct = feed.dry_matter_pct or Decimal(dm_pct)
            if (feed.reorder_level or Decimal("0")) <= 0:
                feed.reorder_level = Decimal(reorder_level)
        await session.flush()

        supplier = suppliers["Rahman Livestock"]
        stock_quantities = {
            "Concentrated Feed": Decimal("600.00"),
            "Green Grass": Decimal("1800.00"),
            "Wheat Bran": Decimal("400.00"),
            "Corn Silage": Decimal("1200.00"),
        }
        for name, quantity in stock_quantities.items():
            feed = feeds[name]
            unit_cost = feed.unit_cost or Decimal("0.00")
            total_cost = (quantity * unit_cost).quantize(Decimal("0.01"))
            entry = FeedStockEntry(
                feed_type_id=feed.feed_type_id,
                entry_date=today - timedelta(days=12),
                quantity_added=quantity,
                unit_cost=unit_cost,
                total_cost=total_cost,
                supplier_id=supplier.supplier_id,
                supplier_name=supplier.name,
                notes="Current-workflow demo stock receipt",
            )
            session.add(entry)
            await session.flush()
            session.add(
                FeedStockMovement(
                    feed_type_id=feed.feed_type_id,
                    movement_type="purchase",
                    quantity_kg=quantity,
                    unit_cost=unit_cost,
                    reference_id=entry.stock_entry_id,
                    notes=entry.notes,
                    created_at=datetime.now(timezone.utc),
                )
            )
            feed.stock_quantity = (feed.stock_quantity or Decimal("0")) + quantity

        base_kg_by_group = {
            "Concentrated Feed": ["1.500", "2.000", "2.500", "3.000", "3.500"],
            "Green Grass": ["4.000", "7.000", "10.000", "13.000", "16.000"],
            "Wheat Bran": ["0.500", "0.750", "1.000", "1.250", "1.500"],
            "Corn Silage": ["3.000", "5.000", "7.000", "9.000", "11.000"],
        }
        existing_rules = {
            (rule.weight_group_id, rule.feed_type_id, rule.stage)
            for rule in (await session.execute(select(RationRule))).scalars()
        }
        for group_index, group in enumerate(groups):
            for feed_name, feed in ((name, feeds[name]) for name in feed_specs):
                key = (group.weight_group_id, feed.feed_type_id, "all")
                if key in existing_rules:
                    continue
                is_concentrate = feed_name in {"Concentrated Feed", "Wheat Bran"}
                session.add(
                    RationRule(
                        weight_group_id=group.weight_group_id,
                        feed_type_id=feed.feed_type_id,
                        daily_kg_per_cow=Decimal(base_kg_by_group[feed_name][group_index]),
                        extra_kg_per_milk_litre=Decimal("0.080") if feed_name == "Concentrated Feed" else Decimal("0.000"),
                        milk_threshold_litres=Decimal("8.000") if is_concentrate else Decimal("0.000"),
                        stage="all",
                    )
                )
                existing_rules.add(key)

        large_group = next(group for group in groups if group.sort_order == 4)
        special_rules = [
            (large_group, feeds["Concentrated Feed"], "lactating", "3.600", "0.120", "8.000"),
            (large_group, feeds["Concentrated Feed"], "pregnant", "3.300", "0.000", "0.000"),
        ]
        for group, feed, stage, daily, extra, threshold in special_rules:
            key = (group.weight_group_id, feed.feed_type_id, stage)
            if key not in existing_rules:
                session.add(
                    RationRule(
                        weight_group_id=group.weight_group_id,
                        feed_type_id=feed.feed_type_id,
                        daily_kg_per_cow=Decimal(daily),
                        extra_kg_per_milk_litre=Decimal(extra),
                        milk_threshold_litres=Decimal(threshold),
                        stage=stage,
                    )
                )
                existing_rules.add(key)

        gc001 = cows["GC-001"]
        gc005 = cows["GC-005"]
        gc006 = cows["GC-006"]
        existing_gc001_breeding = (
            await session.execute(
                select(BreedingRecord)
                .where(BreedingRecord.cow_id == gc001.cow_id, BreedingRecord.outcome == "successful")
                .order_by(BreedingRecord.seed_date.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing_gc001_breeding:
            legacy_check = (
                await session.execute(
                    select(PregnancyReport)
                    .where(PregnancyReport.breeding_id == existing_gc001_breeding.breeding_id)
                    .limit(1)
                )
            ).scalar_one_or_none()
            expected_date = (
                legacy_check.expected_calving_date
                if legacy_check and legacy_check.expected_calving_date
                else existing_gc001_breeding.seed_date + timedelta(days=285)
            )
            confirmed_date = legacy_check.report_date if legacy_check else today - timedelta(days=70)
            confirmed_episode = Pregnancy(
                cow_id=gc001.cow_id,
                breeding_id=existing_gc001_breeding.breeding_id,
                status="confirmed",
                confirmed_date=confirmed_date,
                expected_calving_date=expected_date,
                dry_off_date=expected_date - timedelta(days=60),
                notes="Confirmed pregnancy; dry-off is scheduled before expected calving.",
            )
            session.add(confirmed_episode)
            await session.flush()
            if legacy_check:
                legacy_check.episode_id = confirmed_episode.pregnancy_id
            else:
                session.add(
                    PregnancyReport(
                        cow_id=gc001.cow_id,
                        breeding_id=existing_gc001_breeding.breeding_id,
                        episode_id=confirmed_episode.pregnancy_id,
                        report_date=confirmed_date,
                        status="confirmed",
                        expected_calving_date=expected_date,
                        notes="Veterinary pregnancy check.",
                    )
                )

        suspected_breeding = BreedingRecord(
            cow_id=gc006.cow_id,
            heat_date=today - timedelta(days=40),
            seed_date=today - timedelta(days=37),
            method="artificial_insemination",
            semen_code="WF-AI-SUSPECTED-01",
            semen_provider="District AI Center",
            doctor_name="Dr. Fatema",
            cost=Decimal("2100.00"),
            outcome="pending",
            notes="Current-workflow demo breeding awaiting pregnancy confirmation.",
        )
        session.add(suspected_breeding)
        await session.flush()
        suspected_due_date = suspected_breeding.seed_date + timedelta(days=285)
        suspected_episode = Pregnancy(
            cow_id=gc006.cow_id,
            breeding_id=suspected_breeding.breeding_id,
            status="suspected",
            expected_calving_date=suspected_due_date,
            dry_off_date=suspected_due_date - timedelta(days=60),
            notes="Follow-up pregnancy confirmation is due.",
        )
        session.add(suspected_episode)
        await session.flush()
        session.add(
            PregnancyReport(
                cow_id=gc006.cow_id,
                breeding_id=suspected_breeding.breeding_id,
                episode_id=suspected_episode.pregnancy_id,
                report_date=today - timedelta(days=10),
                status="suspected",
                expected_calving_date=suspected_due_date,
                notes="Early pregnancy signs; recheck recommended.",
            )
        )

        calving_date = today - timedelta(days=10)
        calving_breeding = BreedingRecord(
            cow_id=gc005.cow_id,
            heat_date=calving_date - timedelta(days=297),
            seed_date=calving_date - timedelta(days=295),
            conception_date=calving_date - timedelta(days=293),
            method="artificial_insemination",
            semen_code="WF-AI-CALVING-01",
            semen_provider="District AI Center",
            doctor_name="Dr. Karim",
            cost=Decimal("1900.00"),
            outcome="successful",
            notes="Current-workflow demo breeding linked to a completed calving.",
        )
        session.add(calving_breeding)
        await session.flush()
        calved_episode = Pregnancy(
            cow_id=gc005.cow_id,
            breeding_id=calving_breeding.breeding_id,
            status="confirmed",
            confirmed_date=calving_date - timedelta(days=200),
            expected_calving_date=calving_date,
            dry_off_date=calving_date - timedelta(days=60),
            notes="Completed calving workflow sample.",
        )
        session.add(calved_episode)
        await session.flush()
        session.add(
            PregnancyReport(
                cow_id=gc005.cow_id,
                breeding_id=calving_breeding.breeding_id,
                episode_id=calved_episode.pregnancy_id,
                report_date=calving_date - timedelta(days=60),
                status="confirmed",
                expected_calving_date=calving_date,
                notes="Pregnancy confirmed by veterinary check.",
            )
        )
        await session.flush()
        await record_calving_for_pregnancy(
            session,
            calved_episode,
            CalvingRequest(
                calving_date=calving_date,
                calving_ease="normal",
                live_count=1,
                stillborn_count=0,
                notes="Healthy demo calf; routine calving.",
                calves=[
                    CalvingCalfCreate(
                        current_tag_number=DEMO_CALF_TAG,
                        sex="female",
                        category="dairy",
                        breed="friesian",
                        color="Black and white",
                        birth_weight_kg=Decimal("38.50"),
                        warehouse_id=calf_shed.warehouse_id,
                        notes="Born in the demo calving workflow.",
                    )
                ],
            ),
            DEMO_USER.id,
        )
        await session.flush()

        milking_cows = [cows[tag] for tag in ("GC-001", "GC-002", "GC-003", "GC-004")]
        session_yields = {
            "morning": [Decimal("12.80"), Decimal("10.10"), Decimal("11.40"), Decimal("9.70")],
            "evening": [Decimal("10.50"), Decimal("8.90"), Decimal("9.80"), Decimal("8.40")],
        }
        for shift, yields in session_yields.items():
            batch = MilkProductionBatch(
                production_date=today,
                session=shift,
                total_liters=sum(yields, Decimal("0.00")),
            )
            session.add(batch)
            await session.flush()
            session.add_all(
                [
                    MilkProduction(
                        cow_id=cow.cow_id,
                        batch_id=batch.batch_id,
                        production_date=today,
                        session=shift,
                        liters=liters,
                    )
                    for cow, liters in zip(milking_cows, yields)
                ]
            )

        worker = (
            await session.execute(select(Worker).where(Worker.name == "Abdul Karim").limit(1))
        ).scalar_one()
        advance_date = (today.replace(day=1) - timedelta(days=1)).replace(day=1) + timedelta(days=12)
        session.add(
            WorkerAdvance(
                worker_id=worker.worker_id,
                advance_date=advance_date,
                amount=Decimal("4500.00"),
                notes="Mid-month advance; part of it is deducted in payroll.",
            )
        )
        previous_pay_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        salary = (
            await session.execute(
                select(SalaryPayment)
                .where(SalaryPayment.worker_id == worker.worker_id, SalaryPayment.pay_month == previous_pay_month)
                .limit(1)
            )
        ).scalar_one_or_none()
        if salary:
            salary.advance_deduction = Decimal("1500.00")
            salary.net_paid = (
                salary.base_salary
                - salary.absence_deduction
                - salary.advance_deduction
                + salary.bonus
                + salary.overtime_pay
            )

        customer = (
            await session.execute(select(Customer).where(Customer.name == "Green Valley Dairy").limit(1))
        ).scalar_one()
        draft = SalesInvoice(
            invoice_number=f"WF-{today:%Y%m%d}-DRAFT",
            customer_id=customer.customer_id,
            invoice_date=today,
            due_date=today + timedelta(days=7),
            status="draft",
            subtotal=Decimal("3500.00"),
            discount=Decimal("0.00"),
            total_amount=Decimal("3500.00"),
            paid_amount=Decimal("0.00"),
            notes="Draft invoice for the current-workflow demo.",
        )
        session.add(draft)
        await session.flush()
        session.add(
            SalesInvoiceLine(
                invoice_id=draft.invoice_id,
                item_type="milk",
                description="Fresh milk",
                quantity=Decimal("50.00"),
                unit_price=Decimal("70.00"),
                line_total=Decimal("3500.00"),
            )
        )

        plan_date = today - timedelta(days=1)
        plan = await get_daily_feeding_plan(
            feeding_date=plan_date,
            shift="morning",
            db=session,
            current_user=DEMO_USER,
        )
        confirmation_items = []
        for item in plan["items"]:
            planned = Decimal(str(item["planned_total_kg"]))
            actual = (planned * Decimal("0.97")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            confirmation_items.append(
                FeedingConfirmationItem(
                    feed_type_id=item["feed_type_id"],
                    planned_kg=planned,
                    actual_kg=actual,
                    leftover_kg=Decimal("0.000"),
                )
            )
        if not confirmation_items:
            raise RuntimeError("No ration plan was generated for the demo feeding confirmation.")

        await confirm_daily_feeding(
            FeedingConfirmationCreate(
                feeding_date=plan_date,
                shift="morning",
                items=confirmation_items,
                notes="Confirmed demo ration with actual use below plan.",
            ),
            db=session,
            current_user=DEMO_USER,
        )
        print("Current workflow demo data loaded.")


if __name__ == "__main__":
    asyncio.run(seed_workflows())
