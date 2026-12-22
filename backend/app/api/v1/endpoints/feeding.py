from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional
import uuid
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.exc import IntegrityError

from app.core.database import get_db
from app.core.security import AuthUser, UserRole, get_current_user, require_roles
from app.models.feeding import CowFeedAllocation, Expense, ExpenseCategory, FeedStockEntry, FeedStockMovement, FeedType, FeedingLog, FeedingLogItem, FeedingRecord, RationRule
from app.models.health import Pregnancy
from app.models.safe_data_operations import FeedingLogChangeEvent, FeedingRecordChangeEvent
from app.models.herd import Cow, CowWeightGroup, Supplier, Warehouse, WeightRecord
from app.models.sales import MilkProduction, SalesInvoice, SalesInvoiceLine
from app.schemas.feeding import (
    ExpenseCategoryCreate,
    ExpenseCategoryRead,
    ExpenseCategoryUpdate,
    ExpenseCreate,
    ExpenseRead,
    ExpenseUpdate,
    FeedStockEntryCreate,
    FeedStockAdjustmentCreate,
    FeedStockEntryRead,
    FeedStockEntryUpdate,
    FeedStockMovementRead,
    FeedTypeCreate,
    FeedTypeRead,
    FeedTypeUpdate,
    FeedingLogItemRead,
    FeedingLogRead,
    FeedingLogUpdate,
    FeedingRecordCreate,
    FeedingRecordRead,
    FeedingRecordUpdate,
    RationRuleCreate,
    RationRuleRead,
    RationRuleUpdate,
    FeedingConfirmationCreate,
)
from app.services.safe_data_operations import capture_lifecycle_state, record_lifecycle_changes

router = APIRouter()


def _select_rule_for_cow(
    rules_by_key: dict[tuple[uuid.UUID, str], RationRule],
    weight_group_id: Optional[uuid.UUID],
    gives_milk: bool,
    is_pregnant: bool,
) -> Optional[RationRule]:
    if weight_group_id is None:
        return None
    stage = "lactating" if gives_milk else ("pregnant" if is_pregnant else "dry")
    return rules_by_key.get((weight_group_id, stage)) or rules_by_key.get((weight_group_id, "all"))


def _allocate_feed_item(
    db: AsyncSession,
    log: FeedingLog,
    log_item: FeedingLogItem,
    feed_type_id: uuid.UUID,
    cows: list[Cow],
    targets: dict[uuid.UUID, Decimal],
    weight_by_cow: dict[uuid.UUID, Decimal],
    actual_kg: Decimal,
    total_cost: Decimal,
    unit_cost: Decimal,
    cost_source: str,
    group_actuals: Optional[dict[str, Decimal]] = None,
) -> None:
    """Distribute actual feed kg and cost across weight groups and cows, writing snapshot rows."""
    group_targets: dict[uuid.UUID, Decimal] = {}
    for cow in cows:
        if cow.weight_group_id is None:
            continue
        group_targets[cow.weight_group_id] = group_targets.get(cow.weight_group_id, Decimal("0")) + targets.get(cow.cow_id, Decimal("0"))

    weights = {cow.cow_id: weight_by_cow.get(cow.cow_id, Decimal("1")) for cow in cows}
    total_target = sum(group_targets.values(), Decimal("0"))
    if total_target == 0:
        group_targets = {g: Decimal(sum(1 for c in cows if c.weight_group_id == g)) for g in group_targets}
        total_target = sum(group_targets.values(), Decimal("0"))

    allocations: list[tuple[Cow, Decimal]] = []
    if group_actuals:
        for group_id in group_targets:
            members = [c for c in cows if c.weight_group_id == group_id]
            if not members:
                continue
            group_kg = Decimal(str(group_actuals.get(str(group_id), Decimal("0"))))
            within_weights = {c.cow_id: weights[c.cow_id] for c in members}
            if sum(within_weights.values(), Decimal("0")) <= 0:
                within_weights = {c.cow_id: Decimal("1") for c in members}
            total_weight = sum(within_weights.values(), Decimal("0"))
            for cow in members:
                allocations.append((cow, group_kg * within_weights[cow.cow_id] / total_weight))
    else:
        for group_id, group_target in group_targets.items():
            members = [c for c in cows if c.weight_group_id == group_id]
            if not members or total_target == 0:
                continue
            group_kg = actual_kg * group_target / total_target
            within_weights = {c.cow_id: weights[c.cow_id] for c in members}
            if sum(within_weights.values(), Decimal("0")) <= 0:
                within_weights = {c.cow_id: Decimal("1") for c in members}
            total_weight = sum(within_weights.values(), Decimal("0"))
            for cow in members:
                allocations.append((cow, group_kg * within_weights[cow.cow_id] / total_weight))

    remaining_kg = actual_kg
    remaining_cost = total_cost
    for index, (cow, raw_kg) in enumerate(allocations):
        last = index == len(allocations) - 1
        kg = remaining_kg if last else min(remaining_kg, raw_kg.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
        if actual_kg > 0:
            proportional_cost = (total_cost * kg / actual_kg).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            proportional_cost = Decimal("0.00")
        cost = remaining_cost if last else min(remaining_cost, proportional_cost)
        remaining_kg -= kg
        remaining_cost -= cost
        db.add(
            CowFeedAllocation(
                feeding_log_item_id=log_item.feeding_log_item_id,
                feeding_log_id=log.feeding_log_id,
                cow_id=cow.cow_id,
                feed_type_id=feed_type_id,
                feeding_date=log.feeding_date,
                shift=log.shift,
                weight_group_snapshot=cow.weight_group_id,
                cow_weight_snapshot=weight_by_cow.get(cow.cow_id),
                allocated_kg=kg,
                unit_cost_snapshot=unit_cost,
                allocated_cost=cost,
                cost_source=cost_source,
            )
        )


@router.get("/daily-plan")
async def get_daily_feeding_plan(
    feeding_date: date = Query(default_factory=date.today),
    shift: str = Query("all_day", pattern="^(morning|evening|all_day)$"),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    cows = list((await db.execute(select(Cow).where(Cow.status == "active", Cow.is_archived == False))).scalars().all())
    unassigned = sum(1 for c in cows if c.weight_group_id is None)
    warehouses = {w.warehouse_id: w for w in (await db.execute(select(Warehouse))).scalars().all()}
    groups = {g.weight_group_id: g for g in (await db.execute(select(CowWeightGroup).where(CowWeightGroup.is_active == True, CowWeightGroup.is_archived == False).order_by(CowWeightGroup.sort_order))).scalars().all()}

    pregnant_cow_ids = set(
        (await db.execute(select(Pregnancy.cow_id).where(Pregnancy.status.in_(["confirmed", "suspected"]), Pregnancy.ended_at.is_(None), Pregnancy.is_archived == False))).scalars().all()
    )

    milk_stmt = (
        select(MilkProduction.cow_id, func.sum(MilkProduction.liters))
        .where(
            MilkProduction.production_date == feeding_date,
            MilkProduction.is_archived == False,
            MilkProduction.is_void == False,
        )
        .group_by(MilkProduction.cow_id)
    )
    milk_by_cow = {cow_id: (liters or Decimal("0")) for cow_id, liters in (await db.execute(milk_stmt)).all()}

    rules_stmt = (
        select(RationRule, FeedType)
        .join(FeedType, FeedType.feed_type_id == RationRule.feed_type_id)
        .where(FeedType.is_archived == False)
    )
    rules_by_feed: dict[uuid.UUID, dict[tuple[uuid.UUID, str], RationRule]] = {}
    feed_by_id: dict[uuid.UUID, FeedType] = {}
    for rule, feed in (await db.execute(rules_stmt)).all():
        feed_by_id[feed.feed_type_id] = feed
        rules_by_feed.setdefault(feed.feed_type_id, {})[(rule.weight_group_id, rule.stage)] = rule

    divisor = Decimal("2") if shift in ("morning", "evening") else Decimal("1")
    items = []
    for feed_id, feed in feed_by_id.items():
        feed_rules = rules_by_feed[feed_id]
        group_stats: dict[uuid.UUID, dict] = {
            gid: {
                "weight_group_id": gid,
                "name_en": grp.name_en,
                "name_bn": grp.name_bn,
                "cow_count": 0,
                "base_planned_kg": Decimal("0"),
                "milk_top_up_kg": Decimal("0"),
                "planned_kg": Decimal("0"),
            }
            for gid, grp in groups.items()
        }
        shed_stats: dict[uuid.UUID, dict] = {}
        planned_total = Decimal("0")

        for cow in cows:
            if cow.weight_group_id is None or cow.weight_group_id not in group_stats:
                continue
            rule = _select_rule_for_cow(feed_rules, cow.weight_group_id, cow.gives_milk, cow.cow_id in pregnant_cow_ids)
            base = (rule.daily_kg_per_cow / divisor) if rule else Decimal("0")
            milk = milk_by_cow.get(cow.cow_id, Decimal("0"))
            top_up = (
                (rule.extra_kg_per_milk_litre * max(Decimal("0"), milk - rule.milk_threshold_litres) / divisor)
                if rule
                else Decimal("0")
            )
            cow_plan = base + top_up
            planned_total += cow_plan

            gs = group_stats[cow.weight_group_id]
            gs["cow_count"] += 1
            gs["base_planned_kg"] += base
            gs["milk_top_up_kg"] += top_up
            gs["planned_kg"] += cow_plan

            wh = warehouses.get(cow.warehouse_id)
            if wh:
                ss = shed_stats.setdefault(wh.warehouse_id, {
                    "warehouse_id": wh.warehouse_id,
                    "name": wh.name,
                    "name_bn": wh.name_bn or wh.name,
                    "cow_count": 0,
                    "planned_kg": Decimal("0"),
                })
                ss["cow_count"] += 1
                ss["planned_kg"] += cow_plan

        items.append({
            "feed_type_id": feed.feed_type_id,
            "name": feed.name,
            "name_bn": feed.name_bn,
            "unit": feed.unit,
            "feed_category": feed.feed_category,
            "stock_quantity": feed.stock_quantity,
            "reorder_level": feed.reorder_level,
            "low_stock": (feed.stock_quantity or Decimal("0")) < planned_total or (feed.stock_quantity or Decimal("0")) <= (feed.reorder_level or Decimal("0")),
            "planned_total_kg": planned_total,
            "groups": list(group_stats.values()),
            "sheds": list(shed_stats.values()),
        })

    return {
        "feeding_date": feeding_date,
        "shift": shift,
        "items": items,
        "active_cows_without_group": unassigned,
        "warning": "Assign weight groups to all active cows before relying on these totals." if unassigned else None,
    }


@router.get("/consumption-summary")
async def get_feed_consumption_summary(
    start_date: date,
    end_date: date,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    if end_date < start_date:
        raise HTTPException(status_code=422, detail="End date must be on or after start date.")
    log_cost = (await db.execute(select(func.coalesce(func.sum(FeedingLogItem.total_cost), 0))
        .join(FeedingLog, FeedingLog.feeding_log_id == FeedingLogItem.feeding_log_id)
        .where(FeedingLog.feeding_date >= start_date, FeedingLog.feeding_date <= end_date))).scalar_one()
    legacy_cost = (await db.execute(select(func.coalesce(func.sum(FeedingRecord.cost), 0)).where(
        FeedingRecord.feeding_date >= start_date, FeedingRecord.feeding_date <= end_date,
        FeedingRecord.is_archived == False))).scalar_one()
    purchase_cash = (await db.execute(select(func.coalesce(func.sum(FeedStockEntry.total_cost), 0)).where(
        FeedStockEntry.entry_date >= start_date, FeedStockEntry.entry_date <= end_date,
        FeedStockEntry.is_archived == False))).scalar_one()
    group_rows = (await db.execute(select(CowFeedAllocation.weight_group_snapshot,
        func.sum(CowFeedAllocation.allocated_cost)).join(
        FeedingLogItem, FeedingLogItem.feeding_log_item_id == CowFeedAllocation.feeding_log_item_id
    ).join(FeedingLog, FeedingLog.feeding_log_id == FeedingLogItem.feeding_log_id).where(
        FeedingLog.feeding_date >= start_date, FeedingLog.feeding_date <= end_date
    ).group_by(CowFeedAllocation.weight_group_snapshot))).all()
    return {
        "start_date": start_date, "end_date": end_date,
        "consumed_cost": Decimal(str(log_cost or 0)) + Decimal(str(legacy_cost or 0)),
        "feed_purchases_cash": Decimal(str(purchase_cash or 0)),
        "estimated_cost_by_group": [
            {"weight_group_id": group_id, "allocated_cost": cost} for group_id, cost in group_rows
        ],
    }
                                                                                                                            

@router.get("/ration-rules", response_model=List[RationRuleRead])
async def list_ration_rules(db: AsyncSession = Depends(get_db), current_user: AuthUser = Depends(get_current_user)):
    return list((await db.execute(select(RationRule).order_by(RationRule.weight_group_id, RationRule.feed_type_id))).scalars().all())


@router.post("/ration-rules", response_model=RationRuleRead, status_code=status.HTTP_201_CREATED)
async def create_ration_rule(data: RationRuleCreate, db: AsyncSession = Depends(get_db), current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER]))):
    if not await db.get(CowWeightGroup, data.weight_group_id):
        raise HTTPException(status_code=404, detail="Weight group not found")
    if not await db.get(FeedType, data.feed_type_id):
        raise HTTPException(status_code=404, detail="Feed type not found")
    rule = RationRule(**data.model_dump(), created_by=current_user.id, updated_by=current_user.id)
    db.add(rule)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=409, detail="A ration rule already exists for this group and feed item")
    await db.refresh(rule)
    return rule


@router.patch("/ration-rules/{rule_id}", response_model=RationRuleRead)
async def update_ration_rule(rule_id: uuid.UUID, data: RationRuleUpdate, db: AsyncSession = Depends(get_db), current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER]))):
    rule = await db.get(RationRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Ration rule not found")
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(rule, field, value)
    rule.updated_by = current_user.id
    await db.commit()
    await db.refresh(rule)
    return rule


@router.delete("/ration-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_ration_rule(rule_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER]))):
    rule = await db.get(RationRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Ration rule not found")
    await db.delete(rule)
    await db.commit()
    return None


@router.post("/daily-feeding/confirm", status_code=status.HTTP_201_CREATED)
async def confirm_daily_feeding(data: FeedingConfirmationCreate, db: AsyncSession = Depends(get_db), current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY]))):
    if data.feeding_date > datetime.now(ZoneInfo("Asia/Dhaka")).date():
        raise HTTPException(status_code=422, detail="Future-dated feeding is not allowed")
    if not data.items:
        raise HTTPException(status_code=422, detail="At least one feed item is required")
    if len({item.feed_type_id for item in data.items}) != len(data.items):
        raise HTTPException(status_code=422, detail="Each feed item may appear only once in a confirmation.")
    duplicate = (await db.execute(select(FeedingLog.feeding_log_id).where(
        FeedingLog.feeding_date == data.feeding_date, FeedingLog.shift == data.shift
    ).limit(1))).scalar_one_or_none()
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A feeding log already exists for this date and shift.",
        )
    cows = list((await db.execute(select(Cow).where(Cow.status == "active", Cow.is_archived == False))).scalars().all())
    unassigned = [cow for cow in cows if cow.weight_group_id is None]
    if unassigned:
        raise HTTPException(status_code=422, detail=f"Assign a weight group to {len(unassigned)} active cow(s) before confirming feeding.")
    if not cows:
        raise HTTPException(status_code=422, detail="No active cows")

    pregnant_cow_ids = set(
        (await db.execute(select(Pregnancy.cow_id).where(Pregnancy.status.in_(["confirmed", "suspected"]), Pregnancy.ended_at.is_(None), Pregnancy.is_archived == False))).scalars().all()
    )
    milk_rows = (await db.execute(select(MilkProduction.cow_id, func.sum(MilkProduction.liters)).where(
        MilkProduction.cow_id.in_([c.cow_id for c in cows]), MilkProduction.production_date == data.feeding_date,
        MilkProduction.is_archived == False, MilkProduction.is_void == False
    ).group_by(MilkProduction.cow_id))).all()
    milk_by_cow = {cow_id: liters or Decimal("0") for cow_id, liters in milk_rows}
    latest_weights = (await db.execute(select(WeightRecord).where(
        WeightRecord.cow_id.in_([c.cow_id for c in cows]), WeightRecord.is_archived == False
    ).order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc()))).scalars().all()
    weight_by_cow: dict[uuid.UUID, Decimal] = {}
    for weight in latest_weights:
        weight_by_cow.setdefault(weight.cow_id, weight.weight_kg)

    log = FeedingLog(feeding_date=data.feeding_date, shift=data.shift, status="confirmed", notes=data.notes, created_by=current_user.id, updated_by=current_user.id)
    db.add(log)
    await db.flush()
    results = []
    divisor = Decimal("2") if data.shift in ("morning", "evening") else Decimal("1")

    for entry in data.items:
        feed = await db.get(FeedType, entry.feed_type_id, with_for_update=True)
        if not feed or feed.is_archived:
            raise HTTPException(status_code=404, detail="Feed type not found")
        if entry.substituted_for_feed_type_id is not None:
            sub_feed = await db.get(FeedType, entry.substituted_for_feed_type_id)
            if not sub_feed:
                raise HTTPException(status_code=404, detail="Substituted feed type not found")

        rule_rows = (await db.execute(select(RationRule).where(RationRule.feed_type_id == feed.feed_type_id))).scalars().all()
        rules_by_key = {(r.weight_group_id, r.stage): r for r in rule_rows}

        targets: dict[uuid.UUID, Decimal] = {}
        ration_snapshot: dict[str, dict] = {}
        for cow in cows:
            rule = _select_rule_for_cow(rules_by_key, cow.weight_group_id, cow.gives_milk, cow.cow_id in pregnant_cow_ids)
            milk = milk_by_cow.get(cow.cow_id, Decimal("0"))
            base = (rule.daily_kg_per_cow / divisor) if rule else Decimal("0")
            topup = (rule.extra_kg_per_milk_litre * max(Decimal("0"), milk - rule.milk_threshold_litres) / divisor) if rule else Decimal("0")
            targets[cow.cow_id] = base + topup
            ration_snapshot[str(cow.cow_id)] = {
                "weight_group_id": str(cow.weight_group_id),
                "base_kg": str(base),
                "milk_litres": str(milk),
                "extra_kg_per_milk_litre": str(rule.extra_kg_per_milk_litre if rule else 0),
                "milk_threshold_litres": str(rule.milk_threshold_litres if rule else 0),
                "target_kg": str(base + topup),
                "stage": rule.stage if rule else "all",
                "weight_kg": str(weight_by_cow[cow.cow_id]) if cow.cow_id in weight_by_cow else None,
            }

        calculated_plan = sum(targets.values(), Decimal("0"))
        if abs(entry.planned_kg - calculated_plan) > Decimal("0.001"):
            raise HTTPException(status_code=422, detail=f"Planned quantity for {feed.name} no longer matches the ration plan ({calculated_plan} kg). Refresh the plan.")

        stock = feed.stock_quantity or Decimal("0")
        cost_source = "fallback" if stock < entry.actual_kg else "stock"
        unit_cost = feed.unit_cost or Decimal("0")
        net_consumed_kg = max(Decimal("0"), entry.actual_kg - entry.leftover_kg)
        total_cost = (net_consumed_kg * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        log_item = FeedingLogItem(
            feeding_log_id=log.feeding_log_id,
            feed_type_id=feed.feed_type_id,
            planned_kg=entry.planned_kg,
            actual_kg=entry.actual_kg,
            leftover_kg=entry.leftover_kg,
            unit_cost_snapshot=unit_cost,
            total_cost=total_cost,
            substituted_for_feed_type_id=entry.substituted_for_feed_type_id,
            ration_snapshot=ration_snapshot,
            cost_source=cost_source,
        )
        db.add(log_item)
        await db.flush()

        _allocate_feed_item(
            db=db,
            log=log,
            log_item=log_item,
            feed_type_id=feed.feed_type_id,
            cows=cows,
            targets=targets,
            weight_by_cow=weight_by_cow,
            actual_kg=entry.actual_kg,
            total_cost=total_cost,
            unit_cost=unit_cost,
            cost_source=cost_source,
            group_actuals=entry.group_actuals,
        )

        feed.stock_quantity = stock - entry.actual_kg
        db.add(FeedStockMovement(
            feed_type_id=feed.feed_type_id,
            movement_type="consumption",
            quantity_kg=-entry.actual_kg,
            unit_cost=unit_cost,
            reference_id=log_item.feeding_log_item_id,
            created_at=datetime.now(timezone.utc),
            created_by=current_user.id,
        ))
        if entry.leftover_kg > 0:
            db.add(FeedStockMovement(
                feed_type_id=feed.feed_type_id,
                movement_type="wastage",
                quantity_kg=-entry.leftover_kg,
                unit_cost=unit_cost,
                reference_id=log_item.feeding_log_item_id,
                notes="Recorded leftover/wastage at feeding confirmation",
                created_at=datetime.now(timezone.utc),
                created_by=current_user.id,
            ))

        results.append({
            "feed_type_id": feed.feed_type_id,
            "planned_kg": entry.planned_kg,
            "actual_kg": entry.actual_kg,
            "leftover_kg": entry.leftover_kg,
            "variance_kg": entry.actual_kg - entry.planned_kg,
            "stock_below_zero": feed.stock_quantity < 0,
            "low_stock_warning": feed.stock_quantity <= (feed.reorder_level or 0),
            "cost_source": cost_source,
            "consumed_cost": total_cost,
        })
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A feeding log already exists for this date and shift.",
        )
    return {
        "feeding_log_id": log.feeding_log_id,
        "feeding_date": log.feeding_date,
        "shift": log.shift,
        "duplicate_shift_warning": bool(duplicate),
        "items": results,
    }


@router.get("/daily-feeding/logs", response_model=List[FeedingLogRead])
async def list_daily_feeding_logs(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    shift: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = (
        select(FeedingLog)
        .options(selectinload(FeedingLog.items))
        .order_by(FeedingLog.feeding_date.desc(), FeedingLog.created_at.desc())
        .limit(limit)
    )
    if start_date:
        stmt = stmt.where(FeedingLog.feeding_date >= start_date)
    if end_date:
        stmt = stmt.where(FeedingLog.feeding_date <= end_date)
    if shift:
        stmt = stmt.where(FeedingLog.shift == shift)

    logs = list((await db.execute(stmt)).scalars().all())
    feeds = {f.feed_type_id: f for f in (await db.execute(select(FeedType))).scalars().all()}
    res: list[FeedingLogRead] = []
    for log in logs:
        item_reads = []
        total_cost = Decimal("0.00")
        for item in log.items:
            f = feeds.get(item.feed_type_id)
            total_cost += item.total_cost or Decimal("0.00")
            item_reads.append(
                FeedingLogItemRead(
                    feeding_log_item_id=item.feeding_log_item_id,
                    feed_type_id=item.feed_type_id,
                    feed_name=f.name if f else None,
                    feed_name_bn=f.name_bn if f else None,
                    unit=f.unit if f else None,
                    planned_kg=item.planned_kg,
                    actual_kg=item.actual_kg,
                    leftover_kg=item.leftover_kg,
                    variance_kg=item.actual_kg - item.planned_kg,
                    unit_cost_snapshot=item.unit_cost_snapshot,
                    total_cost=item.total_cost,
                    cost_source=item.cost_source,
                    substituted_for_feed_type_id=item.substituted_for_feed_type_id,
                )
            )
        res.append(
            FeedingLogRead(
                feeding_log_id=log.feeding_log_id,
                feeding_date=log.feeding_date,
                shift=log.shift,
                status=log.status,
                notes=log.notes,
                total_cost=total_cost,
                items=item_reads,
                created_at=log.created_at,
                updated_at=log.updated_at,
                created_by=log.created_by,
                updated_by=log.updated_by,
            )
        )
    return res


@router.patch("/daily-feeding/{feeding_log_id}", response_model=FeedingLogRead)
async def update_daily_feeding_log(
    feeding_log_id: uuid.UUID,
    data: FeedingLogUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    stmt = (
        select(FeedingLog)
        .options(selectinload(FeedingLog.items))
        .where(FeedingLog.feeding_log_id == feeding_log_id)
    )
    log = (await db.execute(stmt)).scalar_one_or_none()
    if not log:
        raise HTTPException(status_code=404, detail="Feeding log not found")

    changes: dict = {}
    if data.notes is not None and data.notes != log.notes:
        changes["notes"] = {"old": log.notes, "new": data.notes}
        log.notes = data.notes

    items_by_id = {item.feeding_log_item_id: item for item in log.items}
    if data.items:
        for edit in data.items:
            item = items_by_id.get(edit.feeding_log_item_id)
            if not item:
                raise HTTPException(status_code=404, detail=f"Feeding log item {edit.feeding_log_item_id} not found")
            if item.actual_kg == edit.actual_kg and item.leftover_kg == edit.leftover_kg:
                continue

            feed = await db.get(FeedType, item.feed_type_id, with_for_update=True)
            if not feed:
                raise HTTPException(status_code=404, detail="Feed type not found")

            old_actual = item.actual_kg
            old_leftover = item.leftover_kg
            delta_kg = old_actual - edit.actual_kg  # positive delta restores stock

            changes[f"item:{feed.name}"] = {
                "old_actual_kg": str(old_actual),
                "new_actual_kg": str(edit.actual_kg),
                "old_leftover_kg": str(old_leftover),
                "new_leftover_kg": str(edit.leftover_kg),
            }

            item.actual_kg = edit.actual_kg
            item.leftover_kg = edit.leftover_kg
            net_consumed = max(Decimal("0"), edit.actual_kg - edit.leftover_kg)
            item.total_cost = (net_consumed * item.unit_cost_snapshot).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            if delta_kg != 0:
                feed.stock_quantity = (feed.stock_quantity or Decimal("0")) + delta_kg
                db.add(FeedStockMovement(
                    feed_type_id=feed.feed_type_id,
                    movement_type="adjustment",
                    quantity_kg=delta_kg,
                    unit_cost=item.unit_cost_snapshot,
                    reference_id=item.feeding_log_item_id,
                    notes=f"Edited confirmed feeding log ({old_actual} -> {edit.actual_kg} kg)",
                    created_at=datetime.now(timezone.utc),
                    created_by=current_user.id,
                ))

            # Recompute cow allocations from the stored ration_snapshot
            await db.execute(delete(CowFeedAllocation).where(CowFeedAllocation.feeding_log_item_id == item.feeding_log_item_id))
            snapshot = item.ration_snapshot or {}
            cow_ids = [uuid.UUID(cid) for cid in snapshot.keys()]
            cows = list((await db.execute(select(Cow).where(Cow.cow_id.in_(cow_ids)))).scalars().all()) if cow_ids else []
            targets: dict[uuid.UUID, Decimal] = {}
            weight_by_cow: dict[uuid.UUID, Decimal] = {}
            for cow in cows:
                snap = snapshot.get(str(cow.cow_id), {})
                targets[cow.cow_id] = Decimal(str(snap.get("target_kg", "0")))
                if snap.get("weight_kg") is not None:
                    weight_by_cow[cow.cow_id] = Decimal(str(snap["weight_kg"]))
                if cow.weight_group_id is None and snap.get("weight_group_id"):
                    cow.weight_group_id = uuid.UUID(snap["weight_group_id"])

            if cows:
                _allocate_feed_item(
                    db=db,
                    log=log,
                    log_item=item,
                    feed_type_id=item.feed_type_id,
                    cows=cows,
                    targets=targets,
                    weight_by_cow=weight_by_cow,
                    actual_kg=item.actual_kg,
                    total_cost=item.total_cost,
                    unit_cost=item.unit_cost_snapshot,
                    cost_source=item.cost_source,
                )

    if changes:
        db.add(FeedingLogChangeEvent(
            feeding_log_id=log.feeding_log_id,
            changes=changes,
            actor_id=current_user.id,
            actor_email=current_user.email,
        ))
    log.updated_by = current_user.id
    await db.commit()
    await db.refresh(log)

    feeds = {f.feed_type_id: f for f in (await db.execute(select(FeedType))).scalars().all()}
    item_reads = []
    total_cost = Decimal("0.00")
    for item in log.items:
        f = feeds.get(item.feed_type_id)
        total_cost += item.total_cost or Decimal("0.00")
        item_reads.append(
            FeedingLogItemRead(
                feeding_log_item_id=item.feeding_log_item_id,
                feed_type_id=item.feed_type_id,
                feed_name=f.name if f else None,
                feed_name_bn=f.name_bn if f else None,
                unit=f.unit if f else None,
                planned_kg=item.planned_kg,
                actual_kg=item.actual_kg,
                leftover_kg=item.leftover_kg,
                variance_kg=item.actual_kg - item.planned_kg,
                unit_cost_snapshot=item.unit_cost_snapshot,
                total_cost=item.total_cost,
                cost_source=item.cost_source,
                substituted_for_feed_type_id=item.substituted_for_feed_type_id,
            )
        )
    return FeedingLogRead(
        feeding_log_id=log.feeding_log_id,
        feeding_date=log.feeding_date,
        shift=log.shift,
        status=log.status,
        notes=log.notes,
        total_cost=total_cost,
        items=item_reads,
        created_at=log.created_at,
        updated_at=log.updated_at,
        created_by=log.created_by,
        updated_by=log.updated_by,
    )


@router.get("/analytics")
async def get_feeding_analytics(
    start_date: date,
    end_date: date,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    if end_date < start_date:
        raise HTTPException(status_code=422, detail="End date must be on or after start date.")

    item_totals = (
        await db.execute(
            select(
                func.coalesce(func.sum(FeedingLogItem.planned_kg), 0),
                func.coalesce(func.sum(FeedingLogItem.actual_kg), 0),
                func.coalesce(func.sum(FeedingLogItem.leftover_kg), 0),
                func.coalesce(func.sum(FeedingLogItem.total_cost), 0),
            )
            .join(FeedingLog, FeedingLog.feeding_log_id == FeedingLogItem.feeding_log_id)
            .where(FeedingLog.feeding_date >= start_date, FeedingLog.feeding_date <= end_date)
        )
    ).first()

    planned_kg = Decimal(str(item_totals[0] or 0))
    actual_kg = Decimal(str(item_totals[1] or 0))
    leftover_kg = Decimal(str(item_totals[2] or 0))
    log_cost = Decimal(str(item_totals[3] or 0))

    legacy_cost = Decimal(str((
        await db.execute(
            select(func.coalesce(func.sum(FeedingRecord.cost), 0)).where(
                FeedingRecord.feeding_date >= start_date,
                FeedingRecord.feeding_date <= end_date,
                FeedingRecord.is_archived == False,
            )
        )
    ).scalar_one() or 0))
    consumed_cost = log_cost + legacy_cost

    purchase_cash = Decimal(str((
        await db.execute(
            select(func.coalesce(func.sum(FeedStockEntry.total_cost), 0)).where(
                FeedStockEntry.entry_date >= start_date,
                FeedStockEntry.entry_date <= end_date,
                FeedStockEntry.is_archived == False,
            )
        )
    ).scalar_one() or 0))

    milk_liters = Decimal(str((
        await db.execute(
            select(func.coalesce(func.sum(MilkProduction.liters), 0)).where(
                MilkProduction.production_date >= start_date,
                MilkProduction.production_date <= end_date,
                MilkProduction.is_archived == False,
                MilkProduction.is_void == False,
            )
        )
    ).scalar_one() or 0))

    milk_rev = Decimal(str((
        await db.execute(
            select(func.coalesce(func.sum(SalesInvoiceLine.line_total), 0))
            .join(SalesInvoice, SalesInvoice.invoice_id == SalesInvoiceLine.invoice_id)
            .where(
                SalesInvoice.invoice_date >= start_date,
                SalesInvoice.invoice_date <= end_date,
                SalesInvoice.status.in_(["issued", "partially_paid", "paid"]),
                SalesInvoiceLine.item_type == "milk",
            )
        )
    ).scalar_one() or 0))

    group_rows = (
        await db.execute(
            select(
                CowFeedAllocation.weight_group_snapshot,
                func.coalesce(func.sum(CowFeedAllocation.allocated_kg), 0),
                func.coalesce(func.sum(CowFeedAllocation.allocated_cost), 0),
            )
            .join(FeedingLogItem, FeedingLogItem.feeding_log_item_id == CowFeedAllocation.feeding_log_item_id)
            .join(FeedingLog, FeedingLog.feeding_log_id == FeedingLogItem.feeding_log_id)
            .where(FeedingLog.feeding_date >= start_date, FeedingLog.feeding_date <= end_date)
            .group_by(CowFeedAllocation.weight_group_snapshot)
        )
    ).all()
    groups = {g.weight_group_id: g for g in (await db.execute(select(CowWeightGroup))).scalars().all()}

    return {
        "start_date": start_date,
        "end_date": end_date,
        "consumed_cost": consumed_cost,
        "feed_purchases_cash": purchase_cash,
        "total_planned_kg": planned_kg,
        "total_actual_kg": actual_kg,
        "total_leftover_kg": leftover_kg,
        "variance_kg": actual_kg - planned_kg,
        "total_milk_liters": milk_liters,
        "cost_per_litre": (consumed_cost / milk_liters).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if milk_liters > 0 else None,
        "milk_revenue": milk_rev,
        "income_over_feed_cost": milk_rev - consumed_cost,
        "by_weight_group": [
            {
                "weight_group_id": gid,
                "name_en": groups[gid].name_en if gid in groups else "Unknown",
                "name_bn": groups[gid].name_bn if gid in groups else "অজানা",
                "allocated_kg": kg,
                "allocated_cost": cost,
                "is_estimated": True,
            }
            for gid, kg, cost in group_rows
        ],
    }


# ---------------------- EXPENSE CATEGORIES ----------------------
@router.get("/categories", response_model=List[ExpenseCategoryRead])
async def list_expense_categories(
    group: Optional[str] = None,
    include_archived: bool = False,
    archived_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = select(ExpenseCategory)
    if group:
        stmt = stmt.where(ExpenseCategory.category_group == group)
    if archived_only:
        stmt = stmt.where(ExpenseCategory.is_archived == True)
    elif not include_archived:
        stmt = stmt.where(ExpenseCategory.is_archived == False)
    return (await db.execute(stmt)).scalars().all()


@router.post("/categories", response_model=ExpenseCategoryRead, status_code=status.HTTP_201_CREATED)
async def create_expense_category(
    data: ExpenseCategoryCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    cat = ExpenseCategory(
        name=data.name,
        name_bn=data.name_bn,
        category_group=data.category_group,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(cat)
    await db.commit()
    await db.refresh(cat)
    return cat


@router.patch("/categories/{category_id}", response_model=ExpenseCategoryRead)
async def update_expense_category(
    category_id: uuid.UUID,
    data: ExpenseCategoryUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    cat = await db.get(ExpenseCategory, category_id)
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")

    lifecycle_before = capture_lifecycle_state(cat)
    update_dict = data.model_dump(exclude_unset=True)
    for field, val in update_dict.items():
        setattr(cat, field, val)
    record_lifecycle_changes(db, cat, lifecycle_before, current_user.id, current_user.email)
    cat.updated_by = current_user.id

    await db.commit()
    await db.refresh(cat)
    return cat


# ---------------------- FEED TYPES ----------------------
@router.get("/feed-types", response_model=List[FeedTypeRead])
async def list_feed_types(
    include_archived: bool = False,
    archived_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = select(FeedType).options(joinedload(FeedType.category))
    if archived_only:
        stmt = stmt.where(FeedType.is_archived == True)
    elif not include_archived:
        stmt = stmt.where(FeedType.is_archived == False)
    feed_types = (await db.execute(stmt)).scalars().unique().all()
    res = []
    for ft in feed_types:
        r = FeedTypeRead.model_validate(ft)
        r.category_name = ft.category.name if ft.category else None
        res.append(r)
    return res


@router.post("/feed-types", response_model=FeedTypeRead, status_code=status.HTTP_201_CREATED)
async def create_feed_type(
    data: FeedTypeCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    cat = await db.get(ExpenseCategory, data.category_id)
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")

    ft = FeedType(
        category_id=data.category_id,
        name=data.name,
        name_bn=data.name_bn,
        unit=data.unit,
        feed_category=data.feed_category,
        dry_matter_pct=data.dry_matter_pct,
        unit_cost=data.unit_cost,
        stock_quantity=data.stock_quantity,
        reorder_level=data.reorder_level,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(ft)
    await db.flush()
    if data.stock_quantity > 0:
        db.add(FeedStockMovement(feed_type_id=ft.feed_type_id, movement_type="adjustment",
            quantity_kg=data.stock_quantity, unit_cost=data.unit_cost,
            notes="Opening balance at feed item creation", created_at=datetime.now(timezone.utc),
            created_by=current_user.id))
    await db.commit()
    await db.refresh(ft)
    r = FeedTypeRead.model_validate(ft)
    r.category_name = cat.name
    return r


@router.patch("/feed-types/{feed_type_id}", response_model=FeedTypeRead)
async def update_feed_type(
    feed_type_id: uuid.UUID,
    data: FeedTypeUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    ft = await db.get(FeedType, feed_type_id)
    if not ft:
        raise HTTPException(status_code=404, detail="Feed type not found")

    lifecycle_before = capture_lifecycle_state(ft)
    update_dict = data.model_dump(exclude_unset=True)
    old_stock = ft.stock_quantity or Decimal("0")
    old_unit_cost = ft.unit_cost or Decimal("0")
    for field, val in update_dict.items():
        setattr(ft, field, val)
    if "stock_quantity" in update_dict:
        delta = (ft.stock_quantity or Decimal("0")) - old_stock
        if delta != 0:
            db.add(FeedStockMovement(feed_type_id=ft.feed_type_id, movement_type="adjustment",
                quantity_kg=delta, unit_cost=ft.unit_cost or Decimal("0"), notes="Manual feed item edit",
                created_at=datetime.now(timezone.utc), created_by=current_user.id))
    if "unit_cost" in update_dict and ft.unit_cost != old_unit_cost:
        db.add(FeedStockMovement(feed_type_id=ft.feed_type_id, movement_type="adjustment",
            quantity_kg=Decimal("0"), unit_cost=ft.unit_cost or Decimal("0"),
            notes="Manual unit-cost correction", created_at=datetime.now(timezone.utc),
            created_by=current_user.id))
    record_lifecycle_changes(db, ft, lifecycle_before, current_user.id, current_user.email)
    ft.updated_by = current_user.id

    await db.commit()
    await db.refresh(ft)
    r = FeedTypeRead.model_validate(ft)
    return r


# ---------------------- FEEDING RECORDS ----------------------
@router.get("/feeding-records", response_model=List[FeedingRecordRead])
async def list_feeding_records(
    cow_id: Optional[uuid.UUID] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    include_archived: bool = False,
    archived_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = (
        select(FeedingRecord)
        .options(
            selectinload(FeedingRecord.feed_type),
            selectinload(FeedingRecord.cow),
        )
        .order_by(FeedingRecord.feeding_date.desc())
    )
    if cow_id:
        stmt = stmt.where(FeedingRecord.cow_id == cow_id)
    if start_date:
        stmt = stmt.where(FeedingRecord.feeding_date >= start_date)
    if end_date:
        stmt = stmt.where(FeedingRecord.feeding_date <= end_date)
    if archived_only:
        stmt = stmt.where(FeedingRecord.is_archived == True)
    elif not include_archived:
        stmt = stmt.where(FeedingRecord.is_archived == False)

    records = (await db.execute(stmt)).scalars().all()
    res = []
    for fr in records:
        res.append(
            FeedingRecordRead(
                feeding_id=fr.feeding_id,
                feed_type_id=fr.feed_type_id,
                feed_name=fr.feed_type.name if fr.feed_type else None,
                feed_name_bn=fr.feed_type.name_bn if fr.feed_type else None,
                unit=fr.feed_type.unit if fr.feed_type else None,
                cow_id=fr.cow_id,
                cow_tag_number=fr.cow.current_tag_number if fr.cow else None,
                feeding_date=fr.feeding_date,
                quantity=fr.quantity,
                cost=fr.cost,
                notes=fr.notes,
                is_archived=fr.is_archived,
                created_at=fr.created_at,
                updated_at=fr.updated_at,
                created_by=fr.created_by,
                updated_by=fr.updated_by,
            )
        )
    return res


@router.post("/feeding-records", response_model=FeedingRecordRead, status_code=status.HTTP_201_CREATED)
async def create_feeding_record(
    data: FeedingRecordCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    ft = await db.get(FeedType, data.feed_type_id)
    if not ft:
        raise HTTPException(status_code=404, detail="Feed type not found")

    unit_cost = data.custom_unit_cost if data.custom_unit_cost is not None else ft.unit_cost
    calculated_cost = (data.quantity * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    record = FeedingRecord(
        feed_type_id=data.feed_type_id,
        cow_id=data.cow_id,
        feeding_date=data.feeding_date,
        quantity=data.quantity,
        cost=calculated_cost,
        notes=data.notes,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    ft.stock_quantity = (ft.stock_quantity or Decimal("0.00")) - data.quantity
    db.add(record)
    db.add(FeedStockMovement(feed_type_id=ft.feed_type_id, movement_type="consumption",
        quantity_kg=-data.quantity, unit_cost=unit_cost, reference_id=record.feeding_id,
        created_at=datetime.now(timezone.utc), created_by=current_user.id))
    await db.commit()
    await db.refresh(record)

    cow_tag = None
    if record.cow_id:
        c = await db.get(Cow, record.cow_id)
        if c:
            cow_tag = c.current_tag_number

    return FeedingRecordRead(
        feeding_id=record.feeding_id,
        feed_type_id=record.feed_type_id,
        feed_name=ft.name,
        feed_name_bn=ft.name_bn,
        unit=ft.unit,
        cow_id=record.cow_id,
        cow_tag_number=cow_tag,
        feeding_date=record.feeding_date,
        quantity=record.quantity,
        cost=record.cost,
        notes=record.notes,
        is_archived=record.is_archived,
        created_at=record.created_at,
        updated_at=record.updated_at,
        created_by=record.created_by,
        updated_by=record.updated_by,
    )


@router.patch("/feeding-records/{feeding_id}", response_model=FeedingRecordRead)
async def update_feeding_record(
    feeding_id: uuid.UUID,
    data: FeedingRecordUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    rec = await db.get(FeedingRecord, feeding_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Feeding record not found")

    lifecycle_before = capture_lifecycle_state(rec)
    before_values = {
        "feed_type_id": rec.feed_type_id,
        "cow_id": rec.cow_id,
        "feeding_date": rec.feeding_date,
        "quantity": rec.quantity,
        "cost": rec.cost,
        "notes": rec.notes,
        "is_archived": rec.is_archived,
    }
    old_feed_type_id = rec.feed_type_id
    old_qty = rec.quantity
    old_unit_cost = (rec.cost / old_qty) if old_qty else Decimal("0")
    old_archived = rec.is_archived

    feed_type_id = data.feed_type_id or rec.feed_type_id
    ft = await db.get(FeedType, feed_type_id)
    if not ft:
        raise HTTPException(status_code=404, detail="Feed type not found")

    if data.feed_type_id is not None:
        rec.feed_type_id = data.feed_type_id
    if data.cow_id is not None:
        rec.cow_id = data.cow_id
    if data.feeding_date is not None:
        rec.feeding_date = data.feeding_date
    if data.notes is not None:
        rec.notes = data.notes
    if data.is_archived is not None:
        rec.is_archived = data.is_archived

    if data.quantity is not None or data.custom_unit_cost is not None or data.feed_type_id is not None:
        qty = data.quantity if data.quantity is not None else rec.quantity
        unit_cost = data.custom_unit_cost if data.custom_unit_cost is not None else ft.unit_cost
        rec.quantity = qty
        rec.cost = (qty * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if not old_archived:
        old_ft = ft if old_feed_type_id == ft.feed_type_id else await db.get(FeedType, old_feed_type_id)
        if old_ft:
            old_ft.stock_quantity = (old_ft.stock_quantity or Decimal("0.00")) + old_qty
            db.add(FeedStockMovement(feed_type_id=old_ft.feed_type_id, movement_type="adjustment",
                quantity_kg=old_qty, unit_cost=old_unit_cost, reference_id=rec.feeding_id,
                created_at=datetime.now(timezone.utc), created_by=current_user.id))
    if not rec.is_archived:
        ft.stock_quantity = (ft.stock_quantity or Decimal("0.00")) - rec.quantity
        new_unit_cost = (rec.cost / rec.quantity) if rec.quantity else Decimal("0")
        db.add(FeedStockMovement(feed_type_id=ft.feed_type_id, movement_type="consumption",
            quantity_kg=-rec.quantity, unit_cost=new_unit_cost, reference_id=rec.feeding_id,
            created_at=datetime.now(timezone.utc), created_by=current_user.id))

    record_lifecycle_changes(db, rec, lifecycle_before, current_user.id, current_user.email)
    rec.updated_by = current_user.id
    changes = {}
    for field, old_value in before_values.items():
        new_value = getattr(rec, field)
        if old_value != new_value:
            changes[field] = {
                "old": old_value.isoformat() if hasattr(old_value, "isoformat") else str(old_value) if isinstance(old_value, Decimal) else str(old_value) if isinstance(old_value, uuid.UUID) else old_value,
                "new": new_value.isoformat() if hasattr(new_value, "isoformat") else str(new_value) if isinstance(new_value, Decimal) else str(new_value) if isinstance(new_value, uuid.UUID) else new_value,
            }
    if changes:
        db.add(FeedingRecordChangeEvent(
            feeding_id=rec.feeding_id,
            changes=changes,
            actor_id=current_user.id,
            actor_email=current_user.email,
        ))
    await db.commit()
    await db.refresh(rec)

    cow_tag = None
    if rec.cow_id:
        c = await db.get(Cow, rec.cow_id)
        if c:
            cow_tag = c.current_tag_number

    return FeedingRecordRead(
        feeding_id=rec.feeding_id,
        feed_type_id=rec.feed_type_id,
        feed_name=ft.name,
        feed_name_bn=ft.name_bn,
        unit=ft.unit,
        cow_id=rec.cow_id,
        cow_tag_number=cow_tag,
        feeding_date=rec.feeding_date,
        quantity=rec.quantity,
        cost=rec.cost,
        notes=rec.notes,
        is_archived=rec.is_archived,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
        created_by=rec.created_by,
        updated_by=rec.updated_by,
    )


@router.get("/stock-movements", response_model=List[FeedStockMovementRead])
async def list_feed_stock_movements(
    feed_type_id: Optional[uuid.UUID] = None,
    movement_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=300),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = select(FeedStockMovement).order_by(FeedStockMovement.created_at.desc()).limit(limit)
    if feed_type_id:
        stmt = stmt.where(FeedStockMovement.feed_type_id == feed_type_id)
    if movement_type:
        stmt = stmt.where(FeedStockMovement.movement_type == movement_type)
    rows = (await db.execute(stmt)).scalars().all()
    feeds = {f.feed_type_id: f for f in (await db.execute(select(FeedType))).scalars().all()}
    return [
        FeedStockMovementRead(
            movement_id=row.movement_id,
            feed_type_id=row.feed_type_id,
            feed_name=feeds[row.feed_type_id].name if row.feed_type_id in feeds else None,
            feed_name_bn=feeds[row.feed_type_id].name_bn if row.feed_type_id in feeds else None,
            unit=feeds[row.feed_type_id].unit if row.feed_type_id in feeds else None,
            movement_type=row.movement_type,
            quantity_kg=row.quantity_kg,
            unit_cost=row.unit_cost,
            reference_id=row.reference_id,
            notes=row.notes,
            created_at=row.created_at.isoformat(),
            created_by=row.created_by,
        )
        for row in rows
    ]


# ---------------------- FEED STOCK ENTRIES ----------------------
@router.get("/stock-entries", response_model=List[FeedStockEntryRead])
async def list_feed_stock_entries(
    feed_type_id: Optional[uuid.UUID] = None,
    include_archived: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = (
        select(FeedStockEntry)
        .options(selectinload(FeedStockEntry.feed_type))
        .order_by(FeedStockEntry.entry_date.desc())
    )
    if feed_type_id:
        stmt = stmt.where(FeedStockEntry.feed_type_id == feed_type_id)
    if not include_archived:
        stmt = stmt.where(FeedStockEntry.is_archived == False)

    rows = (await db.execute(stmt)).scalars().all()
    return [
        FeedStockEntryRead(
            stock_entry_id=row.stock_entry_id,
            feed_type_id=row.feed_type_id,
            feed_name=row.feed_type.name if row.feed_type else None,
            feed_name_bn=row.feed_type.name_bn if row.feed_type else None,
            unit=row.feed_type.unit if row.feed_type else None,
            entry_date=row.entry_date,
            quantity_added=row.quantity_added,
            unit_cost=row.unit_cost,
            total_cost=row.total_cost,
            supplier_id=row.supplier_id,
            supplier_name=row.supplier_name,
            deficit_flagged=row.deficit_flagged,
            notes=row.notes,
            is_archived=row.is_archived,
            created_at=row.created_at,
            updated_at=row.updated_at,
            created_by=row.created_by,
            updated_by=row.updated_by,
        )
        for row in rows
    ]


@router.post("/stock-entries", response_model=FeedStockEntryRead, status_code=status.HTTP_201_CREATED)
async def create_feed_stock_entry(
    data: FeedStockEntryCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    ft = await db.get(FeedType, data.feed_type_id, with_for_update=True)
    if not ft:
        raise HTTPException(status_code=404, detail="Feed type not found")

    resolved_supplier_name = data.supplier_name
    if data.supplier_id is not None and not resolved_supplier_name:
        supplier = await db.get(Supplier, data.supplier_id)
        if not supplier:
            raise HTTPException(status_code=404, detail="Supplier not found")
        resolved_supplier_name = supplier.name

    qty_added = data.quantity_added
    unit_cost = data.unit_cost if data.unit_cost is not None else ft.unit_cost
    total_cost = (qty_added * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    old_stock = ft.stock_quantity or Decimal("0")
    deficit_flagged = old_stock < 0
    if old_stock > 0:
        ft.unit_cost = (((old_stock * (ft.unit_cost or Decimal("0"))) + total_cost) / (old_stock + qty_added)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        ft.unit_cost = unit_cost
    ft.stock_quantity = old_stock + qty_added

    entry = FeedStockEntry(
        feed_type_id=data.feed_type_id,
        entry_date=data.entry_date,
        quantity_added=qty_added,
        unit_cost=unit_cost,
        total_cost=total_cost,
        supplier_id=data.supplier_id,
        supplier_name=resolved_supplier_name,
        deficit_flagged=deficit_flagged,
        notes=data.notes,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(entry)
    db.add(FeedStockMovement(feed_type_id=ft.feed_type_id, movement_type="purchase",
        quantity_kg=qty_added, unit_cost=unit_cost, reference_id=entry.stock_entry_id,
        notes=data.notes, created_at=datetime.now(timezone.utc), created_by=current_user.id))
    await db.commit()
    await db.refresh(entry)

    return FeedStockEntryRead(
        stock_entry_id=entry.stock_entry_id,
        feed_type_id=entry.feed_type_id,
        feed_name=ft.name,
        feed_name_bn=ft.name_bn,
        unit=ft.unit,
        entry_date=entry.entry_date,
        quantity_added=entry.quantity_added,
        unit_cost=entry.unit_cost,
        total_cost=entry.total_cost,
        supplier_id=entry.supplier_id,
        supplier_name=entry.supplier_name,
        deficit_flagged=entry.deficit_flagged,
        notes=entry.notes,
        is_archived=entry.is_archived,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        created_by=entry.created_by,
        updated_by=entry.updated_by,
    )


@router.post("/feed-types/{feed_type_id}/stock-adjustments", status_code=status.HTTP_201_CREATED)
async def adjust_feed_stock(
    feed_type_id: uuid.UUID,
    data: FeedStockAdjustmentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    feed = await db.get(FeedType, feed_type_id, with_for_update=True)
    if not feed:
        raise HTTPException(status_code=404, detail="Feed type not found")
    before = feed.stock_quantity or Decimal("0")
    feed.stock_quantity = before + data.quantity_delta_kg
    db.add(FeedStockMovement(feed_type_id=feed.feed_type_id, movement_type="adjustment",
        quantity_kg=data.quantity_delta_kg, unit_cost=feed.unit_cost or Decimal("0"),
        notes=data.reason, created_at=datetime.now(timezone.utc), created_by=current_user.id))
    await db.commit()
    return {"feed_type_id": feed.feed_type_id, "previous_stock_kg": before,
            "stock_quantity": feed.stock_quantity, "reason": data.reason}


@router.patch("/stock-entries/{stock_entry_id}", response_model=FeedStockEntryRead)
async def update_feed_stock_entry(
    stock_entry_id: uuid.UUID,
    data: FeedStockEntryUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    entry = await db.get(FeedStockEntry, stock_entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Feed stock entry not found")

    ft = await db.get(FeedType, entry.feed_type_id)
    lifecycle_before = capture_lifecycle_state(entry)
    old_archived = entry.is_archived
    if data.is_archived is not None:
        entry.is_archived = data.is_archived
    if data.notes is not None:
        entry.notes = data.notes

    if ft is not None and old_archived != entry.is_archived:
        if entry.is_archived:
            ft.stock_quantity = (ft.stock_quantity or Decimal("0.00")) - entry.quantity_added
            delta = -entry.quantity_added
        else:
            ft.stock_quantity = (ft.stock_quantity or Decimal("0.00")) + entry.quantity_added
            delta = entry.quantity_added
        db.add(FeedStockMovement(feed_type_id=ft.feed_type_id, movement_type="adjustment",
            quantity_kg=delta, unit_cost=entry.unit_cost, reference_id=entry.stock_entry_id,
            created_at=datetime.now(timezone.utc), created_by=current_user.id))

    record_lifecycle_changes(db, entry, lifecycle_before, current_user.id, current_user.email)
    entry.updated_by = current_user.id
    await db.commit()
    await db.refresh(entry)

    return FeedStockEntryRead(
        stock_entry_id=entry.stock_entry_id,
        feed_type_id=entry.feed_type_id,
        feed_name=ft.name if ft else None,
        feed_name_bn=ft.name_bn if ft else None,
        unit=ft.unit if ft else None,
        entry_date=entry.entry_date,
        quantity_added=entry.quantity_added,
        unit_cost=entry.unit_cost,
        total_cost=entry.total_cost,
        notes=entry.notes,
        is_archived=entry.is_archived,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        created_by=entry.created_by,
        updated_by=entry.updated_by,
    )


# ---------------------- EXPENSES ----------------------
@router.get("/expenses", response_model=List[ExpenseRead])
async def list_expenses(
    category_id: Optional[uuid.UUID] = None,
    warehouse_id: Optional[uuid.UUID] = None,
    cow_id: Optional[uuid.UUID] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    include_archived: bool = False,
    archived_only: bool = False,
    include_void: bool = False,
    void_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = (
        select(Expense)
        .options(
            selectinload(Expense.category),
            selectinload(Expense.warehouse),
            selectinload(Expense.cow),
        )
        .order_by(Expense.expense_date.desc())
    )
    if category_id:
        stmt = stmt.where(Expense.category_id == category_id)
    if warehouse_id:
        stmt = stmt.where(Expense.warehouse_id == warehouse_id)
    if cow_id:
        stmt = stmt.where(Expense.cow_id == cow_id)
    if start_date:
        stmt = stmt.where(Expense.expense_date >= start_date)
    if end_date:
        stmt = stmt.where(Expense.expense_date <= end_date)
    if archived_only:
        stmt = stmt.where(Expense.is_archived == True)
    elif not include_archived:
        stmt = stmt.where(Expense.is_archived == False)
    if void_only:
        stmt = stmt.where(Expense.is_void == True)
    elif not include_void:
        stmt = stmt.where(Expense.is_void == False)

    expenses = (await db.execute(stmt)).scalars().all()
    res = []
    for exp in expenses:
        res.append(
            ExpenseRead(
                expense_id=exp.expense_id,
                category_id=exp.category_id,
                category_name=exp.category.name if exp.category else None,
                category_name_bn=exp.category.name_bn if exp.category else None,
                warehouse_id=exp.warehouse_id,
                warehouse_name=exp.warehouse.name if exp.warehouse else None,
                cow_id=exp.cow_id,
                cow_tag_number=exp.cow.current_tag_number if exp.cow else None,
                expense_date=exp.expense_date,
                amount=exp.amount,
                description=exp.description,
                is_archived=exp.is_archived,
                is_void=exp.is_void,
                void_reason=exp.void_reason,
                created_at=exp.created_at,
                updated_at=exp.updated_at,
                created_by=exp.created_by,
                updated_by=exp.updated_by,
            )
        )
    return res


@router.post("/expenses", response_model=ExpenseRead, status_code=status.HTTP_201_CREATED)
async def create_expense(
    data: ExpenseCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    cat = await db.get(ExpenseCategory, data.category_id)
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")
    if cat.category_group == "food":
        raise HTTPException(
            status_code=422,
            detail="Feed purchases must be recorded in Feed Inventory (Stock Entries) and consumption in Daily Feeding to avoid double counting.",
        )

    exp = Expense(
        category_id=data.category_id,
        warehouse_id=data.warehouse_id,
        cow_id=data.cow_id,
        expense_date=data.expense_date,
        amount=data.amount,
        description=data.description,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)

    warehouse_name = None
    if exp.warehouse_id:
        wh = await db.get(Warehouse, exp.warehouse_id)
        if wh:
            warehouse_name = wh.name

    cow_tag = None
    if exp.cow_id:
        c = await db.get(Cow, exp.cow_id)
        if c:
            cow_tag = c.current_tag_number

    return ExpenseRead(
        expense_id=exp.expense_id,
        category_id=exp.category_id,
        category_name=cat.name,
        category_name_bn=cat.name_bn,
        warehouse_id=exp.warehouse_id,
        warehouse_name=warehouse_name,
        cow_id=exp.cow_id,
        cow_tag_number=cow_tag,
        expense_date=exp.expense_date,
        amount=exp.amount,
        description=exp.description,
        is_archived=exp.is_archived,
        is_void=exp.is_void,
        void_reason=exp.void_reason,
        created_at=exp.created_at,
        updated_at=exp.updated_at,
        created_by=exp.created_by,
        updated_by=exp.updated_by,
    )


@router.patch("/expenses/{expense_id}", response_model=ExpenseRead)
async def update_expense(
    expense_id: uuid.UUID,
    data: ExpenseUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    exp = await db.get(Expense, expense_id)
    if not exp:
        raise HTTPException(status_code=404, detail="Expense not found")

    lifecycle_before = capture_lifecycle_state(exp)
    update_dict = data.model_dump(exclude_unset=True)
    for field, val in update_dict.items():
        setattr(exp, field, val)
    record_lifecycle_changes(db, exp, lifecycle_before, current_user.id, current_user.email)
    exp.updated_by = current_user.id

    await db.commit()
    await db.refresh(exp)

    cat = await db.get(ExpenseCategory, exp.category_id)
    warehouse_name = None
    if exp.warehouse_id:
        wh = await db.get(Warehouse, exp.warehouse_id)
        if wh:
            warehouse_name = wh.name

    cow_tag = None
    if exp.cow_id:
        c = await db.get(Cow, exp.cow_id)
        if c:
            cow_tag = c.current_tag_number

    return ExpenseRead(
        expense_id=exp.expense_id,
        category_id=exp.category_id,
        category_name=cat.name if cat else None,
        category_name_bn=cat.name_bn if cat else None,
        warehouse_id=exp.warehouse_id,
        warehouse_name=warehouse_name,
        cow_id=exp.cow_id,
        cow_tag_number=cow_tag,
        expense_date=exp.expense_date,
        amount=exp.amount,
        description=exp.description,
        is_archived=exp.is_archived,
        is_void=exp.is_void,
        void_reason=exp.void_reason,
        created_at=exp.created_at,
        updated_at=exp.updated_at,
        created_by=exp.created_by,
        updated_by=exp.updated_by,
    )
