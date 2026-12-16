from decimal import Decimal
from typing import Optional
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.herd import CowWeightGroup

DEFAULT_WEIGHT_GROUPS = [
    ("Calves", "বাছুর (<২০০ কেজি)", Decimal("0"), Decimal("200"), 1),
    ("Heifers & small cattle", "বকনা ও ছোট গরু (২০০–৩০০ কেজি)", Decimal("200"), Decimal("300"), 2),
    ("Medium cattle", "মাঝারি গরু (৩০০–৪০০ কেজি)", Decimal("300"), Decimal("400"), 3),
    ("Large cattle", "বড় গরু (৪০০–৫০০ কেজি)", Decimal("400"), Decimal("500"), 4),
    ("Heavy cattle", "ভারী গরু (৫০০+ কেজি)", Decimal("500"), None, 5),
]


async def ensure_default_weight_groups(session: AsyncSession) -> list[CowWeightGroup]:
    existing = list(
        (
            await session.execute(
                select(CowWeightGroup).order_by(CowWeightGroup.sort_order, CowWeightGroup.min_kg)
            )
        )
        .scalars()
        .all()
    )
    if existing:
        return existing

    created = [
        CowWeightGroup(
            name_en=name_en,
            name_bn=name_bn,
            min_kg=min_kg,
            max_kg=max_kg,
            sort_order=sort_order,
            is_active=True,
            is_archived=False,
        )
        for name_en, name_bn, min_kg, max_kg, sort_order in DEFAULT_WEIGHT_GROUPS
    ]
    session.add_all(created)
    await session.flush()
    return created


async def find_weight_group_for_weight(
    session: AsyncSession, weight_kg: Decimal
) -> Optional[CowWeightGroup]:
    stmt = (
        select(CowWeightGroup)
        .where(
            CowWeightGroup.is_active == True,
            CowWeightGroup.is_archived == False,
            CowWeightGroup.min_kg <= weight_kg,
            or_(CowWeightGroup.max_kg.is_(None), CowWeightGroup.max_kg > weight_kg),
        )
        .order_by(CowWeightGroup.sort_order)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def default_lowest_weight_group(session: AsyncSession) -> Optional[CowWeightGroup]:
    stmt = (
        select(CowWeightGroup)
        .where(CowWeightGroup.is_active == True, CowWeightGroup.is_archived == False)
        .order_by(CowWeightGroup.sort_order, CowWeightGroup.min_kg)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()
