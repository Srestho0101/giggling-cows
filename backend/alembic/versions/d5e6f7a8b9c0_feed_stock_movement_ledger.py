"""Add append-only feed stock movements and feeding cost source snapshots.

Revision ID: d5e6f7a8b9c0
Revises: d4e5f6a7b8c9
"""
from typing import Sequence, Union
from datetime import datetime, timezone
import uuid

from alembic import op
import sqlalchemy as sa

revision: str = "d5e6f7a8b9c0"
down_revision: Union[str, Sequence[str], None] = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("feeding_log_items", sa.Column("cost_source", sa.String(20), nullable=False, server_default="stock"))
    op.add_column("cow_feed_allocations", sa.Column("cost_source", sa.String(20), nullable=False, server_default="stock"))
    op.create_table(
        "feed_stock_movements",
        sa.Column("movement_id", sa.Uuid(), primary_key=True),
        sa.Column("feed_type_id", sa.Uuid(), sa.ForeignKey("feed_types.feed_type_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("movement_type", sa.String(20), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(10, 3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(10, 2), nullable=False),
        sa.Column("reference_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
    )
    op.create_index("ix_feed_stock_movements_feed_type_id", "feed_stock_movements", ["feed_type_id"])

    connection = op.get_bind()
    now = datetime.now(timezone.utc)
    movement_table = sa.table(
        "feed_stock_movements",
        sa.column("movement_id", sa.Uuid()), sa.column("feed_type_id", sa.Uuid()),
        sa.column("movement_type", sa.String()), sa.column("quantity_kg", sa.Numeric()),
        sa.column("unit_cost", sa.Numeric()), sa.column("reference_id", sa.Uuid()),
        sa.column("notes", sa.Text()), sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("created_by", sa.Uuid()),
    )
    for row in connection.execute(sa.text(
        "SELECT stock_entry_id, feed_type_id, quantity_added, unit_cost, notes "
        "FROM feed_stock_entries WHERE is_archived = false"
    )).mappings():
        connection.execute(movement_table.insert().values(
            movement_id=uuid.uuid4(), feed_type_id=row["feed_type_id"], movement_type="purchase",
            quantity_kg=row["quantity_added"], unit_cost=row["unit_cost"],
            reference_id=row["stock_entry_id"], notes=row["notes"], created_at=now, created_by=None,
        ))
    for row in connection.execute(sa.text(
        "SELECT feeding_id, feed_type_id, quantity, cost "
        "FROM feeding_records WHERE is_archived = false"
    )).mappings():
        unit_cost = (row["cost"] / row["quantity"]) if row["quantity"] else 0
        connection.execute(movement_table.insert().values(
            movement_id=uuid.uuid4(), feed_type_id=row["feed_type_id"], movement_type="consumption",
            quantity_kg=-row["quantity"], unit_cost=unit_cost, reference_id=row["feeding_id"],
            notes="Imported from existing feeding record", created_at=now, created_by=None,
        ))

    # Make the ledger reconcile to each item's current balance, including any
    # historical manual edits that were never recorded as movements.
    feed_rows = connection.execute(sa.text(
        "SELECT ft.feed_type_id, ft.stock_quantity, ft.unit_cost, "
        "COALESCE(SUM(fsm.quantity_kg), 0) AS ledger_quantity "
        "FROM feed_types ft LEFT JOIN feed_stock_movements fsm ON fsm.feed_type_id = ft.feed_type_id "
        "GROUP BY ft.feed_type_id, ft.stock_quantity, ft.unit_cost"
    )).mappings()
    for row in feed_rows:
        delta = row["stock_quantity"] - row["ledger_quantity"]
        if delta:
            connection.execute(movement_table.insert().values(
                movement_id=uuid.uuid4(), feed_type_id=row["feed_type_id"], movement_type="adjustment",
                quantity_kg=delta, unit_cost=row["unit_cost"], reference_id=None,
                notes="Opening stock reconciliation during ledger rollout", created_at=now, created_by=None,
            ))


def downgrade() -> None:
    op.drop_index("ix_feed_stock_movements_feed_type_id", table_name="feed_stock_movements")
    op.drop_table("feed_stock_movements")
    op.drop_column("cow_feed_allocations", "cost_source")
    op.drop_column("feeding_log_items", "cost_source")
