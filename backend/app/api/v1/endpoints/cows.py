from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import List, Optional
import uuid
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.database import get_db
from app.core.security import AuthUser, FarmContext, UserRole, get_current_user, get_farm_context, require_roles
from app.models.feeding import CowFeedAllocation, FeedType, FeedingLog, FeedingLogItem
from app.models.health import BreedingRecord, CalvingEvent, Pregnancy, Sire
from app.models.herd import Cow, CowWeightGroup, CowWarehouseHistory, Supplier, Warehouse, WeightRecord
from app.models.sales import Customer, SalesInvoice, SalesInvoiceLine
from app.schemas.herd import (
    CowCreate,
    CowDetailRead,
    CowFeedAllocationRead,
    CowOffspringRead,
    CowOriginContextRead,
    CowPedigreeNode,
    CowPedigreeRead,
    CowRead,
    CowReproductiveSummaryRead,
    CowSaleRecordRead,
    CowUpdate,
    CowWeightGroupCreate,
    CowWeightGroupRead,
    CowWeightGroupUpdate,
    CowWarehouseHistoryCreate,
    CowWarehouseHistoryRead,
    SupplierCreate,
    SupplierRead,
    SupplierUpdate,
    WarehouseCreate,
    WarehouseRead,
    WarehouseUpdate,
    WeightRecordCreate,
    WeightRecordRead,
    WeightRecordUpdate,
    normalize_cow_category,
    validate_sex_and_cow_type,
)
from app.services.breeding_service import sire_display_name
from app.services.safe_data_operations import capture_lifecycle_state, record_lifecycle_changes
from app.services.storage_service import (
    delete_cow_profile_picture as delete_profile_picture_from_storage,
    fetch_cow_profile_picture as fetch_profile_picture_from_storage,
    upload_cow_profile_picture as upload_profile_picture_to_storage,
)

router = APIRouter()

ALLOWED_IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
MAX_PROFILE_IMAGE_BYTES = 5 * 1024 * 1024


def _dhaka_today() -> date:
    return datetime.now(ZoneInfo("Asia/Dhaka")).date()


def _compute_reweigh_flags(
    today_local: date,
    weight_date: Optional[date],
    weight_source: Optional[str],
    weight_group: Optional[CowWeightGroup],
) -> tuple[bool, bool, Optional[str]]:
    is_stale = weight_date is not None and (today_local - weight_date).days > 60
    is_growing = weight_group is not None and weight_group.sort_order <= 2
    if is_stale:
        return True, True, "growing_group_stale_reweigh" if is_growing else "stale_weight"
    if weight_date is None and weight_group is not None:
        return False, True, "unweighed_group_estimate"
    if weight_source == "estimate" and is_growing:
        return False, True, "growing_group_estimate"
    return False, False, None


async def _validate_no_weight_group_overlap(
    db: AsyncSession,
    min_kg: Decimal,
    max_kg: Optional[Decimal],
    exclude_id: Optional[uuid.UUID] = None,
) -> None:
    if max_kg is not None and max_kg <= min_kg:
        raise HTTPException(status_code=422, detail="max_kg must be greater than min_kg.")
    stmt = select(CowWeightGroup).where(
        CowWeightGroup.is_active == True,
        CowWeightGroup.is_archived == False,
    )
    if exclude_id is not None:
        stmt = stmt.where(CowWeightGroup.weight_group_id != exclude_id)
    existing = (await db.execute(stmt)).scalars().all()
    for grp in existing:
        overlaps = (grp.max_kg is None or min_kg < grp.max_kg) and (
            max_kg is None or grp.min_kg < max_kg
        )
        if overlaps:
            raise HTTPException(
                status_code=422,
                detail=f"Weight range overlaps with existing group '{grp.name_en}'.",
            )


async def weight_group_for(db: AsyncSession, weight: Decimal) -> CowWeightGroup:
    stmt = select(CowWeightGroup).where(
        CowWeightGroup.is_active == True,
        CowWeightGroup.is_archived == False,
        CowWeightGroup.min_kg <= weight,
        or_(CowWeightGroup.max_kg.is_(None), CowWeightGroup.max_kg > weight),
    )
    group = (await db.execute(stmt)).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=422, detail="No active weight group matches this weight.")
    return group


@router.get("/cow-weight-groups", response_model=List[CowWeightGroupRead])
async def list_cow_weight_groups(
    include_archived: bool = False,
    include_inactive: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = select(CowWeightGroup)
    if not include_archived:
        stmt = stmt.where(CowWeightGroup.is_archived == False)
    if not include_inactive:
        stmt = stmt.where(CowWeightGroup.is_active == True)
    stmt = stmt.order_by(CowWeightGroup.sort_order, CowWeightGroup.min_kg)
    return list((await db.execute(stmt)).scalars().all())


@router.post("/cow-weight-groups", response_model=CowWeightGroupRead, status_code=status.HTTP_201_CREATED)
async def create_cow_weight_group(
    data: CowWeightGroupCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    if data.is_active:
        await _validate_no_weight_group_overlap(db, data.min_kg, data.max_kg)
    group = CowWeightGroup(
        **data.model_dump(),
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(group)
    await db.commit()
    await db.refresh(group)
    return group


@router.patch("/cow-weight-groups/{weight_group_id}", response_model=CowWeightGroupRead)
async def update_cow_weight_group(
    weight_group_id: uuid.UUID,
    data: CowWeightGroupUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    group = await db.get(CowWeightGroup, weight_group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Weight group not found")

    lifecycle_before = capture_lifecycle_state(group)
    update_dict = data.model_dump(exclude_unset=True)
    next_min = update_dict.get("min_kg", group.min_kg)
    next_max = update_dict.get("max_kg") if "max_kg" in update_dict else group.max_kg
    next_active = update_dict.get("is_active", group.is_active)
    next_archived = update_dict.get("is_archived", group.is_archived)

    if next_active and not next_archived:
        await _validate_no_weight_group_overlap(db, next_min, next_max, exclude_id=weight_group_id)
    elif next_max is not None and next_max <= next_min:
        raise HTTPException(status_code=422, detail="max_kg must be greater than min_kg.")

    for field, val in update_dict.items():
        setattr(group, field, val)
    record_lifecycle_changes(db, group, lifecycle_before, current_user.id, current_user.email)
    group.updated_by = current_user.id
    await db.commit()
    await db.refresh(group)
    return group


# ---------------------- WAREHOUSES ----------------------
@router.get("/warehouses", response_model=List[WarehouseRead])
async def list_warehouses(
    include_archived: bool = False,
    archived_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    occ_sub = (
        select(Cow.warehouse_id, func.count().label("occupancy"))
        .where(Cow.status == "active", Cow.is_archived == False)
        .group_by(Cow.warehouse_id)
        .subquery()
    )
    stmt = (
        select(Warehouse, func.coalesce(occ_sub.c.occupancy, 0).label("occupancy"))
        .outerjoin(occ_sub, Warehouse.warehouse_id == occ_sub.c.warehouse_id)
    )
    if archived_only:
        stmt = stmt.where(Warehouse.is_archived == True)
    elif not include_archived:
        stmt = stmt.where(Warehouse.is_archived == False)
    rows = (await db.execute(stmt)).all()

    res = []
    for w, occupancy in rows:
        w_read = WarehouseRead.model_validate(w)
        w_read.current_occupancy = occupancy
        res.append(w_read)
    return res


@router.post("/warehouses", response_model=WarehouseRead, status_code=status.HTTP_201_CREATED)
async def create_warehouse(
    data: WarehouseCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    warehouse = Warehouse(
        name=data.name,
        housing_type=data.housing_type,
        capacity=data.capacity,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(warehouse)
    await db.commit()
    await db.refresh(warehouse)
    w_read = WarehouseRead.model_validate(warehouse)
    w_read.current_occupancy = 0
    return w_read


@router.patch("/warehouses/{warehouse_id}", response_model=WarehouseRead)
async def update_warehouse(
    warehouse_id: uuid.UUID,
    data: WarehouseUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    warehouse = await db.get(Warehouse, warehouse_id)
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found")

    lifecycle_before = capture_lifecycle_state(warehouse)
    update_dict = data.model_dump(exclude_unset=True)
    for field, val in update_dict.items():
        setattr(warehouse, field, val)
    record_lifecycle_changes(db, warehouse, lifecycle_before, current_user.id, current_user.email)
    warehouse.updated_by = current_user.id

    await db.commit()
    await db.refresh(warehouse)
    w_read = WarehouseRead.model_validate(warehouse)
    return w_read


# ---------------------- SUPPLIERS ----------------------
@router.get("/suppliers", response_model=List[SupplierRead])
async def list_suppliers(
    include_archived: bool = False,
    archived_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = select(Supplier)
    if archived_only:
        stmt = stmt.where(Supplier.is_archived == True)
    elif not include_archived:
        stmt = stmt.where(Supplier.is_archived == False)
    suppliers = (await db.execute(stmt)).scalars().all()
    return suppliers


@router.post("/suppliers", response_model=SupplierRead, status_code=status.HTTP_201_CREATED)
async def create_supplier(
    data: SupplierCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    supplier = Supplier(
        name=data.name,
        phone=data.phone,
        supplier_type=data.supplier_type,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(supplier)
    await db.commit()
    await db.refresh(supplier)
    return supplier


@router.patch("/suppliers/{supplier_id}", response_model=SupplierRead)
async def update_supplier(
    supplier_id: uuid.UUID,
    data: SupplierUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    supplier = await db.get(Supplier, supplier_id)
    if not supplier:
        raise HTTPException(status_code=404, detail="Supplier not found")

    lifecycle_before = capture_lifecycle_state(supplier)
    update_dict = data.model_dump(exclude_unset=True)
    for field, val in update_dict.items():
        setattr(supplier, field, val)
    record_lifecycle_changes(db, supplier, lifecycle_before, current_user.id, current_user.email)
    supplier.updated_by = current_user.id

    await db.commit()
    await db.refresh(supplier)
    return supplier


# ---------------------- COWS ----------------------
@router.get("/cows", response_model=List[CowRead])
async def list_cows(
    warehouse_id: Optional[uuid.UUID] = None,
    weight_group_id: Optional[uuid.UUID] = None,
    status: Optional[str] = None,
    category: Optional[str] = None,
    sex: Optional[str] = None,
    search: Optional[str] = None,
    include_archived: bool = False,
    archived_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    latest_weight = (
        select(WeightRecord.weight_kg)
        .where(WeightRecord.cow_id == Cow.cow_id, WeightRecord.is_archived == False)
        .order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc())
        .limit(1)
        .correlate(Cow)
        .scalar_subquery()
    )
    latest_weight_date = (
        select(WeightRecord.weigh_date)
        .where(WeightRecord.cow_id == Cow.cow_id, WeightRecord.is_archived == False)
        .order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc())
        .limit(1)
        .correlate(Cow)
        .scalar_subquery()
    )
    latest_weight_source = (
        select(WeightRecord.source)
        .where(WeightRecord.cow_id == Cow.cow_id, WeightRecord.is_archived == False)
        .order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc())
        .limit(1)
        .correlate(Cow)
        .scalar_subquery()
    )
    stmt = (
        select(
            Cow,
            latest_weight.label("latest_weight"),
            latest_weight_date.label("latest_weight_date"),
            latest_weight_source.label("latest_weight_source"),
        )
        .options(
            joinedload(Cow.warehouse),
            joinedload(Cow.supplier),
            joinedload(Cow.dam),
            joinedload(Cow.sire),
            joinedload(Cow.weight_group),
        )
    )

    if archived_only:
        stmt = stmt.where(Cow.is_archived == True)
    elif not include_archived:
        stmt = stmt.where(Cow.is_archived == False)

    if warehouse_id:
        stmt = stmt.where(Cow.warehouse_id == warehouse_id)
    if weight_group_id:
        stmt = stmt.where(Cow.weight_group_id == weight_group_id)
    if status:
        stmt = stmt.where(Cow.status == status)
    if category:
        stmt = stmt.where(Cow.category == category)
    if sex:
        stmt = stmt.where(Cow.sex == sex)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.outerjoin(Warehouse, Cow.warehouse_id == Warehouse.warehouse_id).where(
            or_(
                Cow.current_tag_number.ilike(pattern),
                Cow.category.ilike(pattern),
                Cow.cow_type.ilike(pattern),
                Cow.breed.ilike(pattern),
                Cow.color.ilike(pattern),
                Cow.marking.ilike(pattern),
                Cow.buyer_name.ilike(pattern),
                Cow.notes.ilike(pattern),
                Warehouse.name.ilike(pattern),
            )
        )

    stmt = stmt.order_by(Cow.created_at.desc())
    rows = (await db.execute(stmt)).unique().all()

    results = []
    today_local = _dhaka_today()
    for c, weight, weight_date, weight_source in rows:
        read_obj = CowRead.model_validate(c)
        read_obj.warehouse_name = c.warehouse.name if c.warehouse else None
        read_obj.supplier_name = c.supplier.name if c.supplier else None
        read_obj.dam_tag = c.dam.current_tag_number if c.dam else None
        read_obj.sire_tag = c.sire.current_tag_number if c.sire else None
        read_obj.weight_group_name_en = c.weight_group.name_en if c.weight_group else None
        read_obj.weight_group_name_bn = c.weight_group.name_bn if c.weight_group else None
        read_obj.weight_group_sort_order = c.weight_group.sort_order if c.weight_group else None
        read_obj.latest_weight_kg = weight
        read_obj.latest_weight_date = weight_date or c.weight_recorded_at
        read_obj.latest_weight_source = weight_source or c.weight_source
        is_stale, needs_prompt, reason = _compute_reweigh_flags(
            today_local, weight_date, read_obj.latest_weight_source, c.weight_group
        )
        read_obj.weight_is_stale = is_stale
        read_obj.needs_reweigh_prompt = needs_prompt
        read_obj.reweigh_prompt_reason = reason
        results.append(read_obj)

    return results


@router.get("/cows/unassigned-weight-group", response_model=List[CowRead])
async def list_cows_missing_weight_group(
    db: AsyncSession = Depends(get_db), current_user: AuthUser = Depends(get_current_user)
):
    stmt = select(Cow).options(selectinload(Cow.weight_records)).where(
        Cow.status == "active", Cow.is_archived == False, Cow.weight_group_id.is_(None)
    ).order_by(Cow.current_tag_number)
    cows = (await db.execute(stmt)).scalars().all()
    results = []
    for cow in cows:
        row = CowRead.model_validate(cow)
        weights = [w for w in cow.weight_records if not w.is_archived]
        if weights:
            latest = max(weights, key=lambda w: (w.weigh_date, w.created_at))
            row.latest_weight_kg = latest.weight_kg
            row.latest_weight_date = latest.weigh_date
            row.latest_weight_source = latest.source
            row.weight_is_stale = (datetime.now(ZoneInfo("Asia/Dhaka")).date() - latest.weigh_date).days > 60
        results.append(row)
    return results


@router.get("/cows/{cow_id}", response_model=CowDetailRead)
async def get_cow_detail(
    cow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = (
        select(Cow)
        .options(
            selectinload(Cow.weight_group),
            selectinload(Cow.warehouse),
            selectinload(Cow.supplier),
            selectinload(Cow.dam),
            selectinload(Cow.sire),
            selectinload(Cow.warehouse_history).selectinload(CowWarehouseHistory.warehouse),
            selectinload(Cow.weight_records),
        )
        .where(Cow.cow_id == cow_id)
        .execution_options(populate_existing=True)
    )
    cow = (await db.execute(stmt)).scalar_one_or_none()
    if not cow:
        raise HTTPException(status_code=404, detail="Cow not found")

    detail = CowDetailRead.model_validate(cow)
    detail.warehouse_name = cow.warehouse.name if cow.warehouse else None
    detail.supplier_name = cow.supplier.name if cow.supplier else None
    detail.dam_tag = cow.dam.current_tag_number if cow.dam else None
    detail.sire_tag = cow.sire.current_tag_number if cow.sire else None
    detail.weight_group_name_en = cow.weight_group.name_en if cow.weight_group else None
    detail.weight_group_name_bn = cow.weight_group.name_bn if cow.weight_group else None
    detail.weight_group_sort_order = cow.weight_group.sort_order if cow.weight_group else None

    today_local = _dhaka_today()
    active_weights = [w for w in cow.weight_records if not w.is_archived]
    if active_weights:
        latest_w = max(active_weights, key=lambda w: (w.weigh_date, w.created_at))
        detail.latest_weight_kg = latest_w.weight_kg
        detail.latest_weight_date = latest_w.weigh_date
        detail.latest_weight_source = latest_w.source
    else:
        detail.latest_weight_kg = None
        detail.latest_weight_date = cow.weight_recorded_at
        detail.latest_weight_source = cow.weight_source
    is_stale, needs_prompt, reason = _compute_reweigh_flags(
        today_local,
        latest_w.weigh_date if active_weights else None,
        detail.latest_weight_source,
        cow.weight_group,
    )
    detail.weight_is_stale = is_stale
    detail.needs_reweigh_prompt = needs_prompt
    detail.reweigh_prompt_reason = reason

    sorted_weights = sorted(cow.weight_records, key=lambda w: (w.weigh_date, w.created_at), reverse=True)
    detail.weight_records = [WeightRecordRead.model_validate(w) for w in sorted_weights]

    sorted_warehouse_history = sorted(
        cow.warehouse_history,
        key=lambda m: (m.moved_in_date, m.created_at),
        reverse=True,
    )
    detail.warehouse_history = [
        CowWarehouseHistoryRead(
            movement_id=m.movement_id,
            cow_id=m.cow_id,
            warehouse_id=m.warehouse_id,
            warehouse_name=m.warehouse.name if m.warehouse else None,
            moved_in_date=m.moved_in_date,
            moved_out_date=m.moved_out_date,
            reason=m.reason,
            created_at=m.created_at,
            updated_at=m.updated_at,
            created_by=m.created_by,
            updated_by=m.updated_by,
        )
        for m in sorted_warehouse_history
    ]

    offspring_conditions = [Cow.dam_id == cow_id, Cow.sire_id == cow_id]
    cow_sire_entry = (
        await db.execute(select(Sire).where(Sire.source_type == "on_farm", Sire.cow_id == cow_id))
    ).scalar_one_or_none()
    if cow_sire_entry:
        offspring_conditions.append(Cow.sire_registry_id == cow_sire_entry.sire_id)

    offspring_stmt = (
        select(Cow)
        .options(joinedload(Cow.dam), joinedload(Cow.sire))
        .where(
            Cow.is_archived == False,
            or_(*offspring_conditions),
        )
        .order_by(Cow.birth_date.desc(), Cow.acquisition_date.desc())
    )
    offspring_rows = (await db.execute(offspring_stmt)).scalars().unique().all()

    # Preload origin calvings for offspring to show conception method
    offspring_calving_ids = [c.origin_calving_id for c in offspring_rows if c.origin_calving_id]
    conception_by_calving: dict[uuid.UUID, str] = {}
    if offspring_calving_ids:
        calv_rows = (
            await db.execute(
                select(CalvingEvent)
                .options(joinedload(CalvingEvent.pregnancy).joinedload(Pregnancy.breeding_record))
                .where(CalvingEvent.calving_id.in_(offspring_calving_ids))
            )
        ).scalars().unique().all()
        for ce in calv_rows:
            if ce.pregnancy and ce.pregnancy.breeding_record:
                conception_by_calving[ce.calving_id] = ce.pregnancy.breeding_record.method

    enriched_offspring: List[CowOffspringRead] = []
    for child in offspring_rows:
        is_dam = child.dam_id == cow_id
        other_id = child.sire_id if is_dam else child.dam_id
        other_tag = (
            (child.sire.current_tag_number if child.sire else None)
            if is_dam
            else (child.dam.current_tag_number if child.dam else None)
        )
        enriched_offspring.append(
            CowOffspringRead(
                cow_id=child.cow_id,
                current_tag_number=child.current_tag_number,
                sex=child.sex,
                category=child.category,
                cow_type=child.cow_type,
                birth_date=child.birth_date,
                status=child.status,
                other_parent_id=other_id,
                other_parent_tag=other_tag,
                conception_method=conception_by_calving.get(child.origin_calving_id) if child.origin_calving_id else None,
                birth_weight_kg=child.birth_weight_kg,
            )
        )
    detail.offspring = enriched_offspring

    # Sire display name
    if cow.sire_registry_id:
        sire_entry = (
            await db.execute(select(Sire).options(joinedload(Sire.cow)).where(Sire.sire_id == cow.sire_registry_id))
        ).scalar_one_or_none()
        detail.sire_display_name = sire_display_name(sire_entry)
    elif cow.sire:
        detail.sire_display_name = f"Sire {cow.sire.current_tag_number}"

    # Derived origin & conception context from origin_calving_id
    if cow.origin_calving_id:
        origin_calv = (
            await db.execute(
                select(CalvingEvent)
                .options(
                    joinedload(CalvingEvent.dam),
                    joinedload(CalvingEvent.pregnancy).joinedload(Pregnancy.breeding_record).joinedload(BreedingRecord.sire),
                    joinedload(CalvingEvent.pregnancy).joinedload(Pregnancy.breeding_record).joinedload(BreedingRecord.sire_entry).joinedload(Sire.cow),
                    joinedload(CalvingEvent.pregnancy).joinedload(Pregnancy.sire_entry).joinedload(Sire.cow),
                )
                .where(CalvingEvent.calving_id == cow.origin_calving_id)
            )
        ).scalar_one_or_none()
        if origin_calv:
            preg = origin_calv.pregnancy
            br = preg.breeding_record if preg else None
            gestation_days = (origin_calv.calving_date - br.seed_date).days if br else None
            origin_sire_label = None
            if preg and preg.sire_entry:
                origin_sire_label = sire_display_name(preg.sire_entry)
            elif br:
                origin_sire_label = sire_display_name(br.sire_entry) or (
                    f"Sire {br.sire.current_tag_number}" if br.sire else br.semen_code
                )
            littermates = (
                await db.execute(
                    select(Cow).where(
                        Cow.origin_calving_id == origin_calv.calving_id,
                        Cow.cow_id != cow_id,
                        Cow.is_archived == False,
                    )
                )
            ).scalars().all()
            detail.origin_context = CowOriginContextRead(
                calving_id=origin_calv.calving_id,
                pregnancy_id=origin_calv.pregnancy_id,
                breeding_id=br.breeding_id if br else None,
                dam_id=origin_calv.dam_id,
                dam_tag=origin_calv.dam.current_tag_number if origin_calv.dam else detail.dam_tag,
                sire_display_name=origin_sire_label or detail.sire_display_name,
                conception_method=br.method if br else None,
                insemination_date=br.seed_date if br else None,
                calving_date=origin_calv.calving_date,
                gestation_days=gestation_days,
                calving_ease=origin_calv.calving_ease,
                birth_weight_kg=cow.birth_weight_kg,
                littermates=[CowOffspringRead.model_validate(lm) for lm in littermates],
            )

    # 2-generation pedigree & inbreeding guard IDs
    async def _node_for_cow(target_id: Optional[uuid.UUID]) -> Optional[CowPedigreeNode]:
        if not target_id:
            return None
        c = await db.get(Cow, target_id)
        if not c:
            return None
        return CowPedigreeNode(cow_id=c.cow_id, label=c.current_tag_number, is_external=False)

    dam_node = await _node_for_cow(cow.dam_id)
    sire_node = await _node_for_cow(cow.sire_id)
    if not sire_node and cow.sire_registry_id:
        sire_entry = (
            await db.execute(select(Sire).options(joinedload(Sire.cow)).where(Sire.sire_id == cow.sire_registry_id))
        ).scalar_one_or_none()
        if sire_entry:
            sire_node = CowPedigreeNode(
                cow_id=sire_entry.cow_id,
                sire_registry_id=sire_entry.sire_id,
                label=sire_display_name(sire_entry) or "External AI Sire",
                is_external=sire_entry.source_type == "external_semen",
            )

    mg_dam = await _node_for_cow(cow.dam.dam_id) if cow.dam else None
    mg_sire = await _node_for_cow(cow.dam.sire_id) if cow.dam else None
    if not mg_sire and cow.dam and cow.dam.sire_registry_id:
        ms_entry = (
            await db.execute(select(Sire).options(joinedload(Sire.cow)).where(Sire.sire_id == cow.dam.sire_registry_id))
        ).scalar_one_or_none()
        if ms_entry:
            mg_sire = CowPedigreeNode(
                cow_id=ms_entry.cow_id,
                sire_registry_id=ms_entry.sire_id,
                label=sire_display_name(ms_entry) or "External AI Sire",
                is_external=ms_entry.source_type == "external_semen",
            )
    pg_dam = await _node_for_cow(cow.sire.dam_id) if cow.sire else None
    pg_sire = await _node_for_cow(cow.sire.sire_id) if cow.sire else None

    related_sire_ids = list({
        nid for nid in [cow.sire_registry_id, cow.dam.sire_registry_id if cow.dam else None] if nid is not None
    })
    related_sire_cow_ids = list({
        nid for nid in [
            cow.sire_id,
            cow.dam.sire_id if cow.dam else None,
            cow.sire.sire_id if cow.sire else None,
        ] if nid is not None
    })
    detail.pedigree = CowPedigreeRead(
        dam=dam_node,
        sire=sire_node,
        maternal_grand_dam=mg_dam,
        maternal_grand_sire=mg_sire,
        paternal_grand_dam=pg_dam,
        paternal_grand_sire=pg_sire,
        related_sire_ids=related_sire_ids,
        related_sire_cow_ids=related_sire_cow_ids,
    )

    # Reproductive state summary for female cows
    if cow.sex == "female":
        today = datetime.now(ZoneInfo("Asia/Dhaka")).date()
        active_preg = (
            await db.execute(
                select(Pregnancy)
                .options(joinedload(Pregnancy.breeding_record))
                .where(
                    Pregnancy.cow_id == cow_id,
                    Pregnancy.is_archived == False,
                    Pregnancy.status.in_(["suspected", "confirmed"]),
                    Pregnancy.ended_at.is_(None),
                )
                .order_by(Pregnancy.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_open_br = (
            await db.execute(
                select(BreedingRecord)
                .where(
                    BreedingRecord.cow_id == cow_id,
                    BreedingRecord.is_archived == False,
                    BreedingRecord.outcome == "pending",
                )
                .order_by(BreedingRecord.seed_date.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_calved_preg = (
            await db.execute(
                select(Pregnancy)
                .where(
                    Pregnancy.cow_id == cow_id,
                    Pregnancy.is_archived == False,
                    Pregnancy.status == "calved",
                    Pregnancy.next_breeding_eligible_date.is_not(None),
                )
                .order_by(Pregnancy.ended_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        if active_preg:
            seed_dt = active_preg.breeding_record.seed_date if active_preg.breeding_record else None
            days_preg = (today - seed_dt).days if seed_dt else None
            detail.reproductive_summary = CowReproductiveSummaryRead(
                state="pregnant" if active_preg.status == "confirmed" else "suspected_pregnant",
                days_pregnant=days_preg,
                expected_calving_date=active_preg.expected_calving_date,
                dry_off_date=active_preg.dry_off_date,
                active_pregnancy_id=active_preg.pregnancy_id,
                latest_open_breeding_id=latest_open_br.breeding_id if latest_open_br else None,
            )
        elif latest_open_br:
            detail.reproductive_summary = CowReproductiveSummaryRead(
                state="bred",
                days_since_breeding=(today - latest_open_br.seed_date).days,
                latest_open_breeding_id=latest_open_br.breeding_id,
            )
        elif latest_calved_preg and latest_calved_preg.next_breeding_eligible_date and today < latest_calved_preg.next_breeding_eligible_date:
            detail.reproductive_summary = CowReproductiveSummaryRead(
                state="vwp",
                next_breeding_eligible_date=latest_calved_preg.next_breeding_eligible_date,
            )
        else:
            detail.reproductive_summary = CowReproductiveSummaryRead(state="open")

    sale_stmt = (
        select(SalesInvoiceLine, SalesInvoice, Customer)
        .join(SalesInvoice, SalesInvoiceLine.invoice_id == SalesInvoice.invoice_id)
        .join(Customer, SalesInvoice.customer_id == Customer.customer_id)
        .where(
            SalesInvoiceLine.cow_id == cow_id,
            SalesInvoiceLine.item_type == "animal",
            SalesInvoice.status != "void",
        )
        .order_by(SalesInvoice.invoice_date.desc(), SalesInvoice.created_at.desc())
        .limit(1)
    )
    sale_row = (await db.execute(sale_stmt)).first()
    if sale_row:
        line, invoice, customer = sale_row
        detail.sale_record = CowSaleRecordRead(
            sale_date=cow.sold_date or invoice.invoice_date,
            sale_price=cow.sale_price if cow.sale_price is not None else line.line_total,
            buyer_name=cow.buyer_name or customer.name,
            buyer_phone=cow.buyer_phone or customer.phone,
            buyer_address=cow.buyer_address,
            buyer_type=customer.customer_type,
            customer_id=customer.customer_id,
            invoice_id=invoice.invoice_id,
            invoice_number=invoice.invoice_number,
            invoice_status=invoice.status,
            paid_amount=invoice.paid_amount,
            outstanding_balance=max(Decimal("0.00"), invoice.total_amount - invoice.paid_amount),
            notes=cow.sale_notes or invoice.notes or line.description,
        )
    elif cow.status == "sold" or any(
        [cow.sold_date, cow.sale_price is not None, cow.buyer_name, cow.buyer_phone, cow.buyer_address, cow.sale_notes]
    ):
        detail.sale_record = CowSaleRecordRead(
            sale_date=cow.sold_date,
            sale_price=cow.sale_price,
            buyer_name=cow.buyer_name,
            buyer_phone=cow.buyer_phone,
            buyer_address=cow.buyer_address,
            notes=cow.sale_notes,
        )

    # Estimated feed allocations & daily/monthly feed cost summary
    alloc_stmt = (
        select(CowFeedAllocation, FeedingLogItem, FeedingLog, FeedType, CowWeightGroup)
        .join(FeedingLogItem, FeedingLogItem.feeding_log_item_id == CowFeedAllocation.feeding_log_item_id)
        .join(FeedingLog, FeedingLog.feeding_log_id == FeedingLogItem.feeding_log_id)
        .join(FeedType, FeedType.feed_type_id == FeedingLogItem.feed_type_id)
        .outerjoin(CowWeightGroup, CowWeightGroup.weight_group_id == CowFeedAllocation.weight_group_snapshot)
        .where(CowFeedAllocation.cow_id == cow_id)
        .order_by(FeedingLog.feeding_date.desc(), FeedingLog.created_at.desc())
    )
    alloc_rows = (await db.execute(alloc_stmt)).all()
    cutoff_30 = today_local - timedelta(days=30)
    total_alloc_cost = Decimal("0.00")
    cost_30d = Decimal("0.00")
    cost_today = Decimal("0.00")
    days_with_feed_30d = set()
    alloc_reads: List[CowFeedAllocationRead] = []
    for idx, (alloc, item, log, feed, grp) in enumerate(alloc_rows):
        total_alloc_cost += alloc.allocated_cost
        if log.feeding_date >= cutoff_30:
            cost_30d += alloc.allocated_cost
            days_with_feed_30d.add(log.feeding_date)
        if log.feeding_date == today_local:
            cost_today += alloc.allocated_cost
        if idx < 100:
            alloc_reads.append(
                CowFeedAllocationRead(
                    allocation_id=alloc.allocation_id,
                    feeding_log_id=log.feeding_log_id,
                    feeding_log_item_id=item.feeding_log_item_id,
                    feed_type_id=feed.feed_type_id,
                    feed_name=feed.name,
                    feed_name_bn=feed.name_bn,
                    feeding_date=log.feeding_date,
                    shift=log.shift,
                    weight_group_snapshot=alloc.weight_group_snapshot,
                    weight_group_name_en=grp.name_en if grp else None,
                    weight_group_name_bn=grp.name_bn if grp else None,
                    cow_weight_snapshot=alloc.cow_weight_snapshot,
                    allocated_kg=alloc.allocated_kg,
                    unit_cost_snapshot=alloc.unit_cost_snapshot,
                    allocated_cost=alloc.allocated_cost,
                    cost_source=alloc.cost_source,
                    is_estimated=True,
                )
            )
    detail.estimated_feed_cost_total = total_alloc_cost.quantize(Decimal("0.01"))
    detail.estimated_feed_cost_30d = cost_30d.quantize(Decimal("0.01"))
    detail.estimated_feed_cost_today = cost_today.quantize(Decimal("0.01"))
    detail.estimated_feed_cost_daily_avg = (
        (cost_30d / Decimal(len(days_with_feed_30d))).quantize(Decimal("0.01"))
        if days_with_feed_30d
        else Decimal("0.00")
    )
    detail.feed_cost_is_estimated = True
    detail.feed_allocations = alloc_reads

    return detail


@router.post("/cows", response_model=CowDetailRead, status_code=status.HTTP_201_CREATED)
async def create_cow(
    data: CowCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    # Check active tag uniqueness
    stmt = select(Cow).where(
        Cow.current_tag_number == data.current_tag_number,
        Cow.status != "archived",
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"An active cow with tag number '{data.current_tag_number}' already exists.",
        )

    # Check warehouse exists
    wh = await db.get(Warehouse, data.warehouse_id)
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found")

    initial_group = await db.get(CowWeightGroup, data.weight_group_id) if data.weight_group_id else None
    if data.weight_group_id and (not initial_group or not initial_group.is_active or initial_group.is_archived):
        raise HTTPException(status_code=422, detail="Choose an active weight group.")
    if data.initial_weight_kg is not None:
        initial_group = await weight_group_for(db, data.initial_weight_kg)
    if initial_group is None:
        raise HTTPException(status_code=422, detail="A weight group or initial weight is required.")

    effective_weight_source = (
        data.initial_weight_source
        if data.initial_weight_kg is not None
        else (data.weight_source or "estimate")
    )
    effective_weight_recorded_at = (
        data.acquisition_date if data.initial_weight_kg is not None else _dhaka_today()
    )

    cow = Cow(
        current_tag_number=data.current_tag_number,
        sex=data.sex,
        category=data.category,
        cow_type=data.cow_type,
        breed=data.breed,
        color=data.color,
        marking=data.marking,
        profile_picture_url=data.profile_picture_url,
        birth_date=data.birth_date,
        acquisition_type=data.acquisition_type,
        acquisition_date=data.acquisition_date,
        purchase_price=data.purchase_price,
        supplier_id=data.supplier_id,
        dam_id=data.dam_id,
        sire_id=data.sire_id,
        sire_registry_id=data.sire_registry_id,
        origin_calving_id=data.origin_calving_id,
        birth_weight_kg=data.birth_weight_kg,
        weight_group_id=initial_group.weight_group_id,
        weight_source=effective_weight_source,
        weight_recorded_at=effective_weight_recorded_at,
        warehouse_id=data.warehouse_id,
        status=data.status,
        gives_milk=bool(data.gives_milk) if data.sex == "female" and data.status == "active" else False,
        milking_sessions=list(data.milking_sessions or []) if (data.sex == "female" and data.status == "active" and data.gives_milk) else [],
        sold_date=data.sold_date,
        sale_price=data.sale_price,
        buyer_name=data.buyer_name,
        buyer_phone=data.buyer_phone,
        buyer_address=data.buyer_address,
        sale_notes=data.sale_notes,
        notes=data.notes,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(cow)
    await db.flush()

    # Add initial warehouse movement
    wh_hist = CowWarehouseHistory(
        cow_id=cow.cow_id,
        warehouse_id=cow.warehouse_id,
        moved_in_date=cow.acquisition_date,
        reason="Initial warehouse assignment",
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(wh_hist)

    if data.initial_weight_kg is not None:
        db.add(
            WeightRecord(
                cow_id=cow.cow_id,
                weigh_date=cow.acquisition_date,
                weight_kg=data.initial_weight_kg,
                source=data.initial_weight_source,
                created_by=current_user.id,
                updated_by=current_user.id,
            )
        )

    await db.commit()
    return await get_cow_detail(cow.cow_id, db, current_user)


@router.patch("/cows/{cow_id}", response_model=CowDetailRead)
async def update_cow(
    cow_id: uuid.UUID,
    data: CowUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER])),
):
    cow = await db.get(Cow, cow_id)
    if not cow:
        raise HTTPException(status_code=404, detail="Cow not found")

    lifecycle_before = capture_lifecycle_state(cow)
    # Check tag uniqueness when tag changes
    if data.current_tag_number and data.current_tag_number != cow.current_tag_number:
        stmt = select(Cow).where(
            Cow.current_tag_number == data.current_tag_number,
            Cow.cow_id != cow_id,
            Cow.status != "archived",
        )
        existing = (await db.execute(stmt)).scalar_one_or_none()
        if existing:
            raise HTTPException(
                status_code=400,
                detail=f"An active cow with tag number '{data.current_tag_number}' already exists.",
            )

    # If warehouse is changing, update movement history
    if data.warehouse_id and data.warehouse_id != cow.warehouse_id:
        target_wh = await db.get(Warehouse, data.warehouse_id)
        if not target_wh:
            raise HTTPException(status_code=404, detail="Target warehouse not found")

        today = date.today()
        # Close old movement
        old_mov_stmt = (
            select(CowWarehouseHistory)
            .where(
                CowWarehouseHistory.cow_id == cow_id,
                CowWarehouseHistory.warehouse_id == cow.warehouse_id,
                CowWarehouseHistory.moved_out_date.is_(None),
            )
            .order_by(CowWarehouseHistory.moved_in_date.desc())
        )
        old_mov = (await db.execute(old_mov_stmt)).scalars().first()
        if old_mov:
            old_mov.moved_out_date = today

        # New movement
        new_mov = CowWarehouseHistory(
            cow_id=cow_id,
            warehouse_id=data.warehouse_id,
            moved_in_date=today,
            reason="Transferred to new warehouse",
            created_by=current_user.id,
            updated_by=current_user.id,
        )
        db.add(new_mov)

    update_dict = data.model_dump(exclude_unset=True)

    if "weight_group_id" in update_dict:
        group_id = update_dict["weight_group_id"]
        if group_id is None:
            raise HTTPException(status_code=422, detail="A cow must have a weight group.")
        group = await db.get(CowWeightGroup, group_id)
        if not group or not group.is_active or group.is_archived:
            raise HTTPException(status_code=422, detail="Choose an active weight group.")
        if group_id != cow.weight_group_id:
            update_dict.setdefault("weight_source", update_dict.get("weight_source") or "estimate")
            update_dict["weight_recorded_at"] = _dhaka_today()
    elif cow.weight_group_id is None:
        next_status_check = update_dict.get("status", cow.status)
        if next_status_check == "active" and update_dict.get("is_archived") is not True:
            raise HTTPException(status_code=422, detail="A cow must have a weight group.")

    if update_dict.get("dam_id") == cow_id or update_dict.get("sire_id") == cow_id:
        raise HTTPException(status_code=400, detail="A cow cannot be its own dam or sire.")

    if "category" in update_dict and update_dict["category"] is not None:
        try:
            update_dict["category"] = normalize_cow_category(update_dict["category"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    if "sex" in update_dict or "cow_type" in update_dict:
        next_sex = update_dict.get("sex") or cow.sex
        next_cow_type = update_dict["cow_type"] if "cow_type" in update_dict else cow.cow_type
        try:
            normalized_cow_type = validate_sex_and_cow_type(next_sex, next_cow_type)
            if "cow_type" in update_dict:
                update_dict["cow_type"] = normalized_cow_type
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    next_acquisition = update_dict.get("acquisition_type", cow.acquisition_type)
    next_birth_date = update_dict.get("birth_date", cow.birth_date)
    next_acq_date = update_dict.get("acquisition_date", cow.acquisition_date)

    if next_acquisition == "born_on_farm":
        if update_dict.get("supplier_id") is not None:
            raise HTTPException(status_code=400, detail="Born on farm cows cannot have a supplier.")
        update_dict["supplier_id"] = None
        update_dict["purchase_price"] = Decimal("0")
        if next_birth_date is not None:
            next_acq_date = next_birth_date
            update_dict["acquisition_date"] = next_birth_date

    if next_birth_date is not None and next_acq_date < next_birth_date:
        raise HTTPException(
            status_code=400,
            detail="Acquisition date cannot be earlier than birth date.",
        )

    next_sex = update_dict.get("sex", cow.sex)
    next_status = update_dict.get("status", cow.status)
    if data.is_archived is True:
        next_status = "archived"
    if next_sex == "male" or next_status != "active":
        update_dict["gives_milk"] = False
        update_dict["milking_sessions"] = []
    elif "gives_milk" in update_dict and update_dict["gives_milk"] is not None:
        gives_milk_val = bool(update_dict["gives_milk"])
        update_dict["gives_milk"] = gives_milk_val
        if not gives_milk_val:
            update_dict["milking_sessions"] = []
        elif "milking_sessions" not in update_dict and not cow.milking_sessions:
            update_dict["milking_sessions"] = ["morning", "noon", "evening"]

    for field, val in update_dict.items():
        setattr(cow, field, val)

    if data.is_archived is not None:
        cow.is_archived = data.is_archived
        if data.is_archived:
            cow.status = "archived"
        elif cow.status == "archived":
            cow.status = "active"
    elif "status" in update_dict:
        cow.is_archived = cow.status == "archived"

    if cow.is_archived or cow.status == "archived":
        active_pregnancies = (await db.execute(
            select(Pregnancy).where(
                Pregnancy.cow_id == cow.cow_id,
                Pregnancy.is_archived == False,
                Pregnancy.status.in_(["suspected", "confirmed"]),
            )
        )).scalars().all()
        for preg in active_pregnancies:
            before = capture_lifecycle_state(preg)
            preg.status = "failed"
            preg.ended_at = date.today()
            preg.updated_by = current_user.id
            record_lifecycle_changes(db, preg, before, current_user.id, current_user.email)

    record_lifecycle_changes(db, cow, lifecycle_before, current_user.id, current_user.email)
    cow.updated_by = current_user.id

    await db.commit()
    return await get_cow_detail(cow.cow_id, db, current_user)


# ---------------------- WEIGHT RECORDS ----------------------
@router.post("/cows/{cow_id}/weight", response_model=WeightRecordRead, status_code=status.HTTP_201_CREATED)
async def add_cow_weight_record(
    cow_id: uuid.UUID,
    data: WeightRecordCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    cow = await db.get(Cow, cow_id)
    if not cow:
        raise HTTPException(status_code=404, detail="Cow not found")

    weight_record = WeightRecord(
        cow_id=cow_id,
        weigh_date=data.weigh_date,
        weight_kg=data.weight_kg,
        source=data.source,
        notes=data.notes,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(weight_record)
    await db.flush()
    latest = (await db.execute(select(WeightRecord).where(
        WeightRecord.cow_id == cow_id, WeightRecord.is_archived == False
    ).order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc()).limit(1))).scalar_one_or_none()
    if latest:
        cow.weight_group_id = (await weight_group_for(db, latest.weight_kg)).weight_group_id
        cow.weight_source = latest.source
        cow.weight_recorded_at = latest.weigh_date
    cow.updated_by = current_user.id
    await db.commit()
    await db.refresh(weight_record)
    return weight_record


@router.patch("/cows/{cow_id}/weight/{weight_id}", response_model=WeightRecordRead)
async def update_cow_weight_record(
    cow_id: uuid.UUID,
    weight_id: uuid.UUID,
    data: WeightRecordUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    rec = await db.get(WeightRecord, weight_id)
    if not rec or rec.cow_id != cow_id:
        raise HTTPException(status_code=404, detail="Weight record not found")

    lifecycle_before = capture_lifecycle_state(rec)
    update_dict = data.model_dump(exclude_unset=True)
    for field, val in update_dict.items():
        setattr(rec, field, val)
    await db.flush()
    latest_stmt = (select(WeightRecord).where(WeightRecord.cow_id == cow_id, WeightRecord.is_archived == False)
        .order_by(WeightRecord.weigh_date.desc(), WeightRecord.created_at.desc()))
    latest = (await db.execute(latest_stmt)).scalars().first()
    cow = await db.get(Cow, cow_id)
    if latest:
        cow.weight_group_id = (await weight_group_for(db, latest.weight_kg)).weight_group_id
        cow.weight_source = latest.source
        cow.weight_recorded_at = latest.weigh_date
        cow.updated_by = current_user.id
    record_lifecycle_changes(db, rec, lifecycle_before, current_user.id, current_user.email)
    rec.updated_by = current_user.id

    await db.commit()
    await db.refresh(rec)
    return rec


# ---------------------- WAREHOUSE MOVEMENT ----------------------
@router.post("/cows/{cow_id}/move", response_model=CowDetailRead)
async def move_cow_warehouse(
    cow_id: uuid.UUID,
    data: CowWarehouseHistoryCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    cow = await db.get(Cow, cow_id)
    if not cow:
        raise HTTPException(status_code=404, detail="Cow not found")

    warehouse = await db.get(Warehouse, data.warehouse_id)
    if not warehouse:
        raise HTTPException(status_code=404, detail="Destination warehouse not found")

    if cow.warehouse_id == data.warehouse_id:
        raise HTTPException(status_code=400, detail="Cow is already in the selected warehouse.")

    # Close old movement
    old_mov_stmt = (
        select(CowWarehouseHistory)
        .where(
            CowWarehouseHistory.cow_id == cow_id,
            CowWarehouseHistory.warehouse_id == cow.warehouse_id,
            CowWarehouseHistory.moved_out_date.is_(None),
        )
        .order_by(CowWarehouseHistory.moved_in_date.desc())
    )
    old_mov = (await db.execute(old_mov_stmt)).scalars().first()
    if old_mov:
        old_mov.moved_out_date = data.moved_in_date

    # Add new movement
    new_mov = CowWarehouseHistory(
        cow_id=cow_id,
        warehouse_id=data.warehouse_id,
        moved_in_date=data.moved_in_date,
        reason=data.reason,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(new_mov)

    cow.warehouse_id = data.warehouse_id
    cow.updated_by = current_user.id

    await db.commit()

    return await get_cow_detail(cow.cow_id, db, current_user)


# ---------------------- PROFILE PICTURE ----------------------
@router.get("/cows/{cow_id}/profile-picture")
async def get_cow_profile_picture(
    cow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    cow = await db.get(Cow, cow_id)
    if not cow or not cow.profile_picture_url:
        raise HTTPException(status_code=404, detail="Profile picture not found")

    data, content_type = await fetch_profile_picture_from_storage(cow.profile_picture_url)
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.post("/cows/{cow_id}/profile-picture", response_model=CowDetailRead)
async def upload_cow_profile_picture(
    cow_id: uuid.UUID,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    context: FarmContext = Depends(get_farm_context),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    cow = await db.get(Cow, cow_id)
    if not cow:
        raise HTTPException(status_code=404, detail="Cow not found")

    content_type = (file.content_type or "").lower()
    ext = ALLOWED_IMAGE_TYPES.get(content_type)
    if not ext:
        raise HTTPException(
            status_code=400,
            detail="Unsupported image format. Please upload a JPG, PNG, WebP, or GIF image.",
        )

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    if len(data) > MAX_PROFILE_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Profile picture must be 5 MB or smaller.")

    cow.profile_picture_url = await upload_profile_picture_to_storage(
        farm_id=context.farm_id,
        cow_id=cow_id,
        data=data,
        content_type=content_type,
        ext=ext,
        previous_url=cow.profile_picture_url,
    )
    cow.updated_by = current_user.id
    await db.commit()
    return await get_cow_detail(cow_id, db, current_user)


@router.delete("/cows/{cow_id}/profile-picture", response_model=CowDetailRead)
async def delete_cow_profile_picture(
    cow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])),
):
    cow = await db.get(Cow, cow_id)
    if not cow:
        raise HTTPException(status_code=404, detail="Cow not found")

    await delete_profile_picture_from_storage(cow.profile_picture_url)

    cow.profile_picture_url = None
    cow.updated_by = current_user.id
    await db.commit()
    return await get_cow_detail(cow_id, db, current_user)
