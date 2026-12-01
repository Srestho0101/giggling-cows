from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import AuthUser, UserRole, get_current_user, require_roles
from app.models.simple_cow import SimpleCow
from app.schemas.simple_cow import (
    SIMPLE_COW_FIELDS,
    SimpleCowCreate,
    SimpleCowRead,
    SimpleCowUpdate,
)

router = APIRouter()


@router.get("", response_model=List[SimpleCowRead])
async def list_simple_cows(
    search: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user),
):
    stmt = select(SimpleCow).order_by(SimpleCow.created_at.desc())
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(*(getattr(SimpleCow, field).ilike(pattern) for field in SIMPLE_COW_FIELDS))
        )
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.post("", response_model=SimpleCowRead, status_code=status.HTTP_201_CREATED)
async def create_simple_cow(
    payload: SimpleCowCreate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(
        require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])
    ),
):
    row = SimpleCow(
        **payload.model_dump(),
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.patch("/{simple_cow_id}", response_model=SimpleCowRead)
async def update_simple_cow(
    simple_cow_id: uuid.UUID,
    payload: SimpleCowUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(
        require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])
    ),
):
    row = await db.get(SimpleCow, simple_cow_id)
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Simple cow record not found")

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(row, field, value)

    if not any(getattr(row, field) is not None for field in SIMPLE_COW_FIELDS):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Please keep at least one field filled in.",
        )

    row.updated_by = current_user.id
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/{simple_cow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_simple_cow(
    simple_cow_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: AuthUser = Depends(
        require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.DATA_ENTRY])
    ),
):
    row = await db.get(SimpleCow, simple_cow_id)
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Simple cow record not found")

    await db.delete(row)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
