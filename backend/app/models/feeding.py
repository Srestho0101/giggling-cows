import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, JSON, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import UniqueConstraint

from app.core.database import ArchiveAuditMixin, AuditMixin, Base, TenantMixin, VoidAuditMixin


class ExpenseCategory(Base, TenantMixin, AuditMixin, ArchiveAuditMixin):
    __tablename__ = "expense_categories"

    category_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    name_bn: Mapped[str] = mapped_column(String(100), nullable=False)
    category_group: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # 'food' | 'miscellaneous'
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Relationships
    feed_types: Mapped[List["FeedType"]] = relationship("FeedType", back_populates="category")
    expenses: Mapped[List["Expense"]] = relationship("Expense", back_populates="category")


class FeedType(Base, TenantMixin, AuditMixin, ArchiveAuditMixin):
    __tablename__ = "feed_types"

    feed_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("expense_categories.category_id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    name_bn: Mapped[str] = mapped_column(String(100), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="kg")  # kg, bundle, bag, liter
    feed_category: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)  # roughage, concentrate, supplement
    dry_matter_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), nullable=True)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=0.00)
    stock_quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=0.00)
    reorder_level: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=0.00)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Relationships
    category: Mapped["ExpenseCategory"] = relationship("ExpenseCategory", back_populates="feed_types")
    feeding_records: Mapped[List["FeedingRecord"]] = relationship("FeedingRecord", back_populates="feed_type")
    stock_entries: Mapped[List["FeedStockEntry"]] = relationship("FeedStockEntry", back_populates="feed_type")


class RationRule(Base, TenantMixin, AuditMixin):
    __tablename__ = "ration_rules"
    __table_args__ = (UniqueConstraint("weight_group_id", "feed_type_id", "stage", name="uq_ration_group_feed_stage"),)
    ration_rule_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    weight_group_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("cow_weight_groups.weight_group_id", ondelete="CASCADE"), nullable=False)
    feed_type_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("feed_types.feed_type_id", ondelete="CASCADE"), nullable=False)
    daily_kg_per_cow: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False, default=0)
    extra_kg_per_milk_litre: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False, default=0)
    milk_threshold_litres: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False, default=0)
    stage: Mapped[str] = mapped_column(String(20), nullable=False, default="all")


class FeedingLog(Base, TenantMixin, AuditMixin):
    __tablename__ = "feeding_logs"
    __table_args__ = (
        UniqueConstraint(
            "farm_id",
            "feeding_date",
            "shift",
            name="uq_feeding_log_farm_date_shift",
        ),
    )
    feeding_log_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    feeding_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    shift: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="confirmed", server_default="confirmed")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    items: Mapped[List["FeedingLogItem"]] = relationship("FeedingLogItem", cascade="all, delete-orphan")


class FeedingLogItem(Base, TenantMixin):
    __tablename__ = "feeding_log_items"
    feeding_log_item_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    feeding_log_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("feeding_logs.feeding_log_id", ondelete="CASCADE"), nullable=False)
    feed_type_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("feed_types.feed_type_id", ondelete="RESTRICT"), nullable=False)
    planned_kg: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    actual_kg: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    leftover_kg: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False, default=0, server_default="0")
    unit_cost_snapshot: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    substituted_for_feed_type_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid(as_uuid=True), ForeignKey("feed_types.feed_type_id", ondelete="SET NULL"), nullable=True)
    ration_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    cost_source: Mapped[str] = mapped_column(String(20), nullable=False, default="stock")


class CowFeedAllocation(Base, TenantMixin):
    __tablename__ = "cow_feed_allocations"
    allocation_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    feeding_log_item_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("feeding_log_items.feeding_log_item_id", ondelete="CASCADE"), nullable=False, index=True)
    feeding_log_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid(as_uuid=True), ForeignKey("feeding_logs.feeding_log_id", ondelete="CASCADE"), nullable=True, index=True)
    cow_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("cows.cow_id", ondelete="RESTRICT"), nullable=False, index=True)
    feed_type_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid(as_uuid=True), ForeignKey("feed_types.feed_type_id", ondelete="RESTRICT"), nullable=True, index=True)
    feeding_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    shift: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    weight_group_snapshot: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    cow_weight_snapshot: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 2), nullable=True)
    allocated_kg: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    unit_cost_snapshot: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    allocated_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    cost_source: Mapped[str] = mapped_column(String(20), nullable=False, default="stock")


class FeedStockMovement(Base, TenantMixin):
    __tablename__ = "feed_stock_movements"
    movement_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    feed_type_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("feed_types.feed_type_id", ondelete="RESTRICT"), nullable=False, index=True)
    movement_type: Mapped[str] = mapped_column(String(20), nullable=False)
    quantity_kg: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    reference_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)


class FeedStockEntry(Base, TenantMixin, AuditMixin, ArchiveAuditMixin):
    __tablename__ = "feed_stock_entries"

    stock_entry_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    feed_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("feed_types.feed_type_id", ondelete="RESTRICT"), nullable=False
    )
    entry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    quantity_added: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=0.00)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0.00)
    supplier_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid(as_uuid=True), ForeignKey("suppliers.supplier_id", ondelete="SET NULL"), nullable=True)
    supplier_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    deficit_flagged: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Relationships
    feed_type: Mapped["FeedType"] = relationship("FeedType", back_populates="stock_entries")


class FeedingRecord(Base, TenantMixin, AuditMixin, ArchiveAuditMixin):
    __tablename__ = "feeding_records"

    feeding_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    feed_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("feed_types.feed_type_id", ondelete="RESTRICT"), nullable=False
    )
    cow_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("cows.cow_id", ondelete="RESTRICT"), nullable=True
    )
    feeding_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Relationships
    feed_type: Mapped["FeedType"] = relationship("FeedType", back_populates="feeding_records")
    cow: Mapped[Optional["Cow"]] = relationship("Cow")


class Expense(Base, TenantMixin, AuditMixin, ArchiveAuditMixin, VoidAuditMixin):
    __tablename__ = "expenses"

    expense_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("expense_categories.category_id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouses.warehouse_id", ondelete="RESTRICT"), nullable=True
    )
    cow_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("cows.cow_id", ondelete="RESTRICT"), nullable=True
    )
    expense_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_void: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    void_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Relationships
    category: Mapped["ExpenseCategory"] = relationship("ExpenseCategory", back_populates="expenses")
    warehouse: Mapped[Optional["Warehouse"]] = relationship("Warehouse")
    cow: Mapped[Optional["Cow"]] = relationship("Cow")
