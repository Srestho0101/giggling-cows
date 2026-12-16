import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import AuthUser, get_current_user
from app.models.safe_data_operations import FeedingLogChangeEvent, FeedingRecordChangeEvent
from app.schemas.common import FeedingLogChangeEventRead, FeedingRecordChangeEventRead, SafeDataOperationEventRead
from app.services.safe_data_operations import list_lifecycle_events

router = APIRouter()


@router.get("/safe-data-operations", response_model=list[SafeDataOperationEventRead])
async def get_safe_data_operation_history(
    entity_type: str = Query(..., min_length=1, max_length=80),
    entity_id: uuid.UUID = Query(...),
    limit: int = Query(100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    return await list_lifecycle_events(db, entity_type, entity_id, limit)


@router.get("/feeding-records/{feeding_id}/changes", response_model=list[FeedingRecordChangeEventRead])
async def get_feeding_record_change_history(
    feeding_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = (
        select(FeedingRecordChangeEvent)
        .where(FeedingRecordChangeEvent.feeding_id == feeding_id)
        .order_by(FeedingRecordChangeEvent.occurred_at.desc())
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())


@router.get("/feeding-logs/{feeding_log_id}/changes", response_model=list[FeedingLogChangeEventRead])
async def get_feeding_log_change_history(
    feeding_log_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = (
        select(FeedingLogChangeEvent)
        .where(FeedingLogChangeEvent.feeding_log_id == feeding_log_id)
        .order_by(FeedingLogChangeEvent.occurred_at.desc())
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())
