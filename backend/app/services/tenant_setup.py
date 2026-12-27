import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Farm


DEFAULT_FARM_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


async def ensure_default_farm_context(session: AsyncSession) -> uuid.UUID:
    farm = await session.get(Farm, DEFAULT_FARM_ID)
    if farm is None:
        session.add(
            Farm(
                farm_id=DEFAULT_FARM_ID,
                name="Giggling Cows",
                timezone="UTC",
                currency="BDT",
                lifecycle_state="active",
            )
        )
        await session.flush()

    session.info["tenant_farm_id"] = DEFAULT_FARM_ID
    return DEFAULT_FARM_ID
