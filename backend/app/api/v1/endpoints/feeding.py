from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.database import get_db
from app.core.security import AuthUser, UserRole, get_current_user, require_roles
from app.models.feeding import CowFeedAllocation, Expense, ExpenseCategory, FeedStockEntry, FeedType, FeedingLog, FeedingLogItem, FeedingRecord, RationRule
from app.models.safe_data_operations import FeedingRecordChangeEvent
from app.models.herd import Cow, CowWeightGroup, Warehouse
from app.models.sales import MilkProduction
from app.schemas.feeding import (
    ExpenseCategoryCreate,
    ExpenseCategoryRead,
    ExpenseCategoryUpdate,
    ExpenseCreate,
    ExpenseRead,
    ExpenseUpdate,
    FeedStockEntryCreate,
    FeedStockEntryRead,
    FeedStockEntryUpdate,
    FeedTypeCreate,
    FeedTypeRead,
    FeedTypeUpdate,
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


@router.get("/daily-plan")
async def get_daily_feeding_plan(
    feeding_date: date = Query(default_factory=date.today),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    counts_stmt = (
        select(Cow.weight_group_id, func.count(Cow.cow_id))
        .where(Cow.status == "active", Cow.is_archived == False)
        .group_by(Cow.weight_group_id)
    )
    group_counts = dict((await db.execute(counts_stmt)).all())
    unassigned = int(group_counts.pop(None, 0))
    milk_stmt = (
        select(Cow.weight_group_id, MilkProduction.cow_id, func.sum(MilkProduction.liters))
        .join(MilkProduction, MilkProduction.cow_id == Cow.cow_id)
        .where(Cow.status == "active", Cow.is_archived == False,
               MilkProduction.production_date == feeding_date,
               MilkProduction.is_archived == False, MilkProduction.is_void == False)
        .group_by(Cow.weight_group_id, MilkProduction.cow_id)
    )
    milk_by_group = {}
    for group_id, cow_id, liters in (await db.execute(milk_stmt)).all():
        if group_id is not None:
            milk_by_group.setdefault(group_id, []).append((cow_id, liters or Decimal("0")))
    rules_stmt = select(RationRule, FeedType, CowWeightGroup).join(
        FeedType, FeedType.feed_type_id == RationRule.feed_type_id
    ).join(CowWeightGroup, CowWeightGroup.weight_group_id == RationRule.weight_group_id)
    rules = (await db.execute(rules_stmt)).all()
    items = {}
    for rule, feed, group in rules:
        count = int(group_counts.get(group.weight_group_id, 0))
        milk_top_up = sum(
            (rule.extra_kg_per_milk_litre * max(Decimal("0"), liters - rule.milk_threshold_litres)
             for _, liters in milk_by_group.get(group.weight_group_id, [])),
            Decimal("0"),
        )
        planned = rule.daily_kg_per_cow * count + milk_top_up
        item = items.setdefault(feed.feed_type_id, {
            "feed_type_id": feed.feed_type_id, "name": feed.name, "name_bn": feed.name_bn,
            "stock_quantity": feed.stock_quantity, "planned_total_kg": Decimal("0"), "groups": [],
        })
        item["planned_total_kg"] += planned
        item["groups"].append({"weight_group_id": group.weight_group_id, "name_en": group.name_en,
                               "name_bn": group.name_bn, "cow_count": count, "base_planned_kg": rule.daily_kg_per_cow * count,
                               "milk_top_up_kg": milk_top_up, "planned_kg": planned})
    return {"feeding_date": feeding_date, "items": list(items.values()),
            "active_cows_without_group": unassigned,
            "warning": "Assign weight groups to all active cows before relying on these totals." if unassigned else None}
                                                                                                                            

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


@router.post("/daily-feeding/confirm", status_code=status.HTTP_201_CREATED)
async def confirm_daily_feeding(data: FeedingConfirmationCreate, db: AsyncSession = Depends(get_db), current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY]))):
    if data.feeding_date > date.today():
        raise HTTPException(status_code=422, detail="Future-dated feeding is not allowed")
    if not data.items:
        raise HTTPException(status_code=422, detail="At least one feed item is required")
    cows = list((await db.execute(select(Cow).where(Cow.status == "active", Cow.is_archived == False, Cow.weight_group_id.is_not(None)))).scalars().all())
    if not cows:
        raise HTTPException(status_code=422, detail="No active cows with assigned weight groups")
    log = FeedingLog(feeding_date=data.feeding_date, shift=data.shift, notes=data.notes, created_by=current_user.id, updated_by=current_user.id)
    db.add(log)
    await db.flush()
    results = []
    for entry in data.items:
        feed = await db.get(FeedType, entry.feed_type_id, with_for_update=True)
        if not feed:
            raise HTTPException(status_code=404, detail="Feed type not found")
        unit_cost = feed.unit_cost or Decimal("0")
        total_cost = (entry.actual_kg * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        rule_rows = (await db.execute(select(RationRule).where(RationRule.feed_type_id == feed.feed_type_id))).scalars().all()
        ration = {str(r.weight_group_id): str(r.daily_kg_per_cow) for r in rule_rows}
        log_item = FeedingLogItem(feeding_log_id=log.feeding_log_id, feed_type_id=feed.feed_type_id,
            planned_kg=entry.planned_kg, actual_kg=entry.actual_kg, unit_cost_snapshot=unit_cost,
            total_cost=total_cost, ration_snapshot=ration)
        db.add(log_item)
        await db.flush()
        weights = {}
        cow_weights = {}
        for cow in cows:
            latest = (await db.execute(select(WeightRecord).where(WeightRecord.cow_id == cow.cow_id, WeightRecord.is_archived == False).order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc()).limit(1))).scalar_one_or_none()
            target = Decimal(ration.get(str(cow.weight_group_id), "0"))
            weights[cow.cow_id] = target * (latest.weight_kg if latest else Decimal("1"))
            cow_weights[cow.cow_id] = latest.weight_kg if latest else None
        total_weight = sum(weights.values(), Decimal("0"))
        if total_weight > 0:
            for cow in cows:
                kg = entry.actual_kg * weights[cow.cow_id] / total_weight
                if kg <= 0: continue
                db.add(CowFeedAllocation(feeding_log_item_id=log_item.feeding_log_item_id, cow_id=cow.cow_id,
                    weight_group_snapshot=cow.weight_group_id, cow_weight_snapshot=cow_weights[cow.cow_id],
                    allocated_kg=kg, unit_cost_snapshot=unit_cost,
                    allocated_cost=(kg * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)))
        feed.stock_quantity = (feed.stock_quantity or Decimal("0")) - entry.actual_kg
        results.append({"feed_type_id": feed.feed_type_id, "stock_below_zero": feed.stock_quantity < 0, "consumed_cost": total_cost})
    await db.commit()
    return {"feeding_log_id": log.feeding_log_id, "feeding_date": log.feeding_date, "shift": log.shift, "items": results}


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
        unit_cost=data.unit_cost,
        stock_quantity=data.stock_quantity,
        reorder_level=data.reorder_level,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(ft)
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
    for field, val in update_dict.items():
        setattr(ft, field, val)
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
    if not rec.is_archived:
        ft.stock_quantity = (ft.stock_quantity or Decimal("0.00")) - rec.quantity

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
    ft = await db.get(FeedType, data.feed_type_id)
    if not ft:
        raise HTTPException(status_code=404, detail="Feed type not found")

    unit_cost = data.unit_cost if data.unit_cost is not None else ft.unit_cost
    total_cost = (data.quantity_added * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    entry = FeedStockEntry(
        feed_type_id=data.feed_type_id,
        entry_date=data.entry_date,
        quantity_added=data.quantity_added,
        unit_cost=unit_cost,
        total_cost=total_cost,
        notes=data.notes,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    ft.stock_quantity = (ft.stock_quantity or Decimal("0.00")) + data.quantity_added
    if data.unit_cost is not None:
        ft.unit_cost = data.unit_cost
    db.add(entry)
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
        notes=entry.notes,
        is_archived=entry.is_archived,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        created_by=entry.created_by,
        updated_by=entry.updated_by,
    )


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
        else:
            ft.stock_quantity = (ft.stock_quantity or Decimal("0.00")) + entry.quantity_added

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
