import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import AsyncGenerator
from sqlalchemy import DateTime, ForeignKey, Uuid, event, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, with_loader_criteria

from app.core.config import settings

engine_kwargs = {
    "echo": False,
    "future": True,
    "pool_pre_ping": True,
    "connect_args": settings.database_connect_args,
}

if not settings.DATABASE_URL.startswith("sqlite"):
    engine_kwargs.update({
        "pool_size": 3,
        "max_overflow": 2,
        "pool_timeout": 10,
        "pool_recycle": 280,
    })

engine = create_async_engine(
    settings.async_database_url,
    **engine_kwargs,
)

async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


tenant_farm_id: ContextVar[uuid.UUID | None] = ContextVar(
    "tenant_farm_id",
    default=None,
)


class TenantMixin:
    farm_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("farms.farm_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )


@event.listens_for(AsyncSession.sync_session_class, "do_orm_execute")
def scope_orm_reads(execute_state):
    farm_id = execute_state.session.info.get("tenant_farm_id", tenant_farm_id.get())

    if execute_state.is_select:
        execute_state.statement = execute_state.statement.options(
            with_loader_criteria(
                TenantMixin,
                lambda cls: cls.farm_id == farm_id
                if farm_id is not None
                else cls.farm_id.is_(None),
                include_aliases=True,
            )
        )
        return

    if execute_state.is_update or execute_state.is_delete:
        table = getattr(execute_state.statement, "table", None)
        if table is not None and "farm_id" in table.c:
            predicate = (
                table.c.farm_id == farm_id
                if farm_id is not None
                else table.c.farm_id.is_(None)
            )
            execute_state.statement = execute_state.statement.where(predicate)


@event.listens_for(AsyncSession.sync_session_class, "before_flush")
def assign_and_verify_tenant(session, flush_context, instances):
    farm_id = session.info.get("tenant_farm_id", tenant_farm_id.get())

    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        if not isinstance(obj, TenantMixin):
            continue
        if obj in session.new:
            if farm_id is None:
                raise ValueError("Farm context is required for tenant-owned records")
            obj.farm_id = farm_id
        elif farm_id is None:
            raise ValueError("Farm context is required for tenant-owned records")
        elif obj.farm_id != farm_id:
            raise ValueError("Cross-farm record mutation is forbidden")


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )


class AuditMixin(TimestampMixin):
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )


class ArchiveAuditMixin:
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class VoidAuditMixin:
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_maker() as session:
        try:
            yield session
            # Writes commit inside endpoints. Only flush a leftover transaction
            # so pure reads do not pay an extra COMMIT round-trip.
            if session.is_active and (session.new or session.dirty or session.deleted):
                await session.commit()
        except Exception:
            await session.rollback()
            raise
