"""Persist daily feeding confirmations and estimated cow allocations.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, Sequence[str], None] = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table("feeding_logs", sa.Column("feeding_log_id", sa.Uuid(), primary_key=True), sa.Column("feeding_date", sa.Date(), nullable=False), sa.Column("shift", sa.String(20), nullable=False), sa.Column("notes", sa.Text()), sa.Column("created_at", sa.DateTime(timezone=True)), sa.Column("updated_at", sa.DateTime(timezone=True)), sa.Column("created_by", sa.Uuid()), sa.Column("updated_by", sa.Uuid()))
    op.create_index("ix_feeding_logs_feeding_date", "feeding_logs", ["feeding_date"])
    op.create_table("feeding_log_items", sa.Column("feeding_log_item_id", sa.Uuid(), primary_key=True), sa.Column("feeding_log_id", sa.Uuid(), sa.ForeignKey("feeding_logs.feeding_log_id", ondelete="CASCADE"), nullable=False), sa.Column("feed_type_id", sa.Uuid(), sa.ForeignKey("feed_types.feed_type_id", ondelete="RESTRICT"), nullable=False), sa.Column("planned_kg", sa.Numeric(10,3), nullable=False), sa.Column("actual_kg", sa.Numeric(10,3), nullable=False), sa.Column("unit_cost_snapshot", sa.Numeric(10,2), nullable=False), sa.Column("total_cost", sa.Numeric(12,2), nullable=False), sa.Column("ration_snapshot", sa.JSON(), nullable=False))
    op.create_table("cow_feed_allocations", sa.Column("allocation_id", sa.Uuid(), primary_key=True), sa.Column("feeding_log_item_id", sa.Uuid(), sa.ForeignKey("feeding_log_items.feeding_log_item_id", ondelete="CASCADE"), nullable=False), sa.Column("cow_id", sa.Uuid(), sa.ForeignKey("cows.cow_id", ondelete="RESTRICT"), nullable=False), sa.Column("weight_group_snapshot", sa.Uuid(), nullable=False), sa.Column("cow_weight_snapshot", sa.Numeric(8,2)), sa.Column("allocated_kg", sa.Numeric(10,3), nullable=False), sa.Column("unit_cost_snapshot", sa.Numeric(10,2), nullable=False), sa.Column("allocated_cost", sa.Numeric(12,2), nullable=False))
    op.create_index("ix_cow_feed_allocations_feeding_log_item_id", "cow_feed_allocations", ["feeding_log_item_id"])
    op.create_index("ix_cow_feed_allocations_cow_id", "cow_feed_allocations", ["cow_id"])

def downgrade() -> None:
    op.drop_table("cow_feed_allocations")
    op.drop_table("feeding_log_items")
    op.drop_index("ix_feeding_logs_feeding_date", table_name="feeding_logs")
    op.drop_table("feeding_logs")
