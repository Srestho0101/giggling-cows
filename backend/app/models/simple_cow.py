import uuid
from typing import Optional
from sqlalchemy import String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import AuditMixin, Base, TenantMixin


class SimpleCow(Base, TenantMixin, AuditMixin):
    """Standalone cow register table intentionally unlinked from all other tables."""

    __tablename__ = "simple_cows"

    simple_cow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    purchase_date: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    weight: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    birth_date: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    color: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    marking: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    breed: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    ownership: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    insemination: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    child_birth: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
