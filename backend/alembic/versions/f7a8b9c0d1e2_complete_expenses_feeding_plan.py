"""Complete expenses and weight-group feeding plan schema additions.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f7a8b9c0d1e2"
down_revision: Union[str, Sequence[str], None] = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cows", sa.Column("weight_source", sa.String(20), nullable=True))
    op.add_column("cows", sa.Column("weight_recorded_at", sa.Date(), nullable=True))
    op.add_column("weight_records", sa.Column("notes", sa.Text(), nullable=True))

    op.add_column("feed_types", sa.Column("feed_category", sa.String(30), nullable=True))
    op.add_column("feed_types", sa.Column("dry_matter_pct", sa.Numeric(5, 2), nullable=True))

    op.drop_constraint("uq_ration_group_feed", "ration_rules", type_="unique")
    op.create_unique_constraint(
        "uq_ration_group_feed_stage",
        "ration_rules",
        ["weight_group_id", "feed_type_id", "stage"],
    )

    op.add_column(
        "feeding_logs",
        sa.Column("status", sa.String(20), nullable=False, server_default="confirmed"),
    )
    op.add_column(
        "feeding_log_items",
        sa.Column("leftover_kg", sa.Numeric(10, 3), nullable=False, server_default="0"),
    )
    op.add_column(
        "feeding_log_items",
        sa.Column("substituted_for_feed_type_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_feeding_log_items_substituted_for",
        "feeding_log_items",
        "feed_types",
        ["substituted_for_feed_type_id"],
        ["feed_type_id"],
        ondelete="SET NULL",
    )

    op.add_column("cow_feed_allocations", sa.Column("feeding_log_id", sa.Uuid(), nullable=True))
    op.add_column("cow_feed_allocations", sa.Column("feed_type_id", sa.Uuid(), nullable=True))
    op.add_column("cow_feed_allocations", sa.Column("feeding_date", sa.Date(), nullable=True))
    op.add_column("cow_feed_allocations", sa.Column("shift", sa.String(20), nullable=True))
    op.create_foreign_key(
        "fk_cow_feed_allocations_log",
        "cow_feed_allocations",
        "feeding_logs",
        ["feeding_log_id"],
        ["feeding_log_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_cow_feed_allocations_feed_type",
        "cow_feed_allocations",
        "feed_types",
        ["feed_type_id"],
        ["feed_type_id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_cow_feed_allocations_feeding_log_id", "cow_feed_allocations", ["feeding_log_id"])
    op.create_index("ix_cow_feed_allocations_feed_type_id", "cow_feed_allocations", ["feed_type_id"])
    op.create_index("ix_cow_feed_allocations_feeding_date", "cow_feed_allocations", ["feeding_date"])

    # Backfill denormalized allocation fields from feeding_log_items & feeding_logs
    op.execute(
        sa.text(
            "UPDATE cow_feed_allocations cfa "
            "SET feeding_log_id = fli.feeding_log_id, "
            "    feed_type_id = fli.feed_type_id, "
            "    feeding_date = fl.feeding_date, "
            "    shift = fl.shift "
            "FROM feeding_log_items fli "
            "JOIN feeding_logs fl ON fl.feeding_log_id = fli.feeding_log_id "
            "WHERE cfa.feeding_log_item_id = fli.feeding_log_item_id"
        )
    )

    op.add_column("feed_stock_entries", sa.Column("supplier_id", sa.Uuid(), nullable=True))
    op.add_column("feed_stock_entries", sa.Column("supplier_name", sa.String(150), nullable=True))
    op.add_column(
        "feed_stock_entries",
        sa.Column("deficit_flagged", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_foreign_key(
        "fk_feed_stock_entries_supplier",
        "feed_stock_entries",
        "suppliers",
        ["supplier_id"],
        ["supplier_id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "feeding_log_change_events",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("feeding_log_id", sa.Uuid(), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_email", sa.String(320), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_feeding_log_change_events_feeding_log_id",
        "feeding_log_change_events",
        ["feeding_log_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_feeding_log_change_events_feeding_log_id", table_name="feeding_log_change_events")
    op.drop_table("feeding_log_change_events")

    op.drop_constraint("fk_feed_stock_entries_supplier", "feed_stock_entries", type_="foreignkey")
    op.drop_column("feed_stock_entries", "deficit_flagged")
    op.drop_column("feed_stock_entries", "supplier_name")
    op.drop_column("feed_stock_entries", "supplier_id")

    op.drop_index("ix_cow_feed_allocations_feeding_date", table_name="cow_feed_allocations")
    op.drop_index("ix_cow_feed_allocations_feed_type_id", table_name="cow_feed_allocations")
    op.drop_index("ix_cow_feed_allocations_feeding_log_id", table_name="cow_feed_allocations")
    op.drop_constraint("fk_cow_feed_allocations_feed_type", "cow_feed_allocations", type_="foreignkey")
    op.drop_constraint("fk_cow_feed_allocations_log", "cow_feed_allocations", type_="foreignkey")
    op.drop_column("cow_feed_allocations", "shift")
    op.drop_column("cow_feed_allocations", "feeding_date")
    op.drop_column("cow_feed_allocations", "feed_type_id")
    op.drop_column("cow_feed_allocations", "feeding_log_id")

    op.drop_constraint("fk_feeding_log_items_substituted_for", "feeding_log_items", type_="foreignkey")
    op.drop_column("feeding_log_items", "substituted_for_feed_type_id")
    op.drop_column("feeding_log_items", "leftover_kg")
    op.drop_column("feeding_logs", "status")

    op.drop_constraint("uq_ration_group_feed_stage", "ration_rules", type_="unique")
    op.create_unique_constraint("uq_ration_group_feed", "ration_rules", ["weight_group_id", "feed_type_id"])

    op.drop_column("feed_types", "dry_matter_pct")
    op.drop_column("feed_types", "feed_category")

    op.drop_column("weight_records", "notes")
    op.drop_column("cows", "weight_recorded_at")
    op.drop_column("cows", "weight_source")
