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

    with op.batch_alter_table("ration_rules") as batch_op:
        batch_op.drop_constraint("uq_ration_group_feed", type_="unique")
        batch_op.create_unique_constraint(
            "uq_ration_group_feed_stage",
            ["weight_group_id", "feed_type_id", "stage"],
        )

    op.add_column(
        "feeding_logs",
        sa.Column("status", sa.String(20), nullable=False, server_default="confirmed"),
    )
    with op.batch_alter_table("feeding_log_items") as batch_op:
        batch_op.add_column(
            sa.Column("leftover_kg", sa.Numeric(10, 3), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("substituted_for_feed_type_id", sa.Uuid(), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_feeding_log_items_substituted_for",
            "feed_types",
            ["substituted_for_feed_type_id"],
            ["feed_type_id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("cow_feed_allocations") as batch_op:
        batch_op.add_column(sa.Column("feeding_log_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("feed_type_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("feeding_date", sa.Date(), nullable=True))
        batch_op.add_column(sa.Column("shift", sa.String(20), nullable=True))
        batch_op.create_foreign_key(
            "fk_cow_feed_allocations_log",
            "feeding_logs",
            ["feeding_log_id"],
            ["feeding_log_id"],
            ondelete="CASCADE",
        )
        batch_op.create_foreign_key(
            "fk_cow_feed_allocations_feed_type",
            "feed_types",
            ["feed_type_id"],
            ["feed_type_id"],
            ondelete="RESTRICT",
        )
    op.create_index("ix_cow_feed_allocations_feeding_log_id", "cow_feed_allocations", ["feeding_log_id"])
    op.create_index("ix_cow_feed_allocations_feed_type_id", "cow_feed_allocations", ["feed_type_id"])
    op.create_index("ix_cow_feed_allocations_feeding_date", "cow_feed_allocations", ["feeding_date"])

    # Backfill denormalized allocation fields from feeding_log_items & feeding_logs
    if op.get_bind().dialect.name == "sqlite":
        op.execute(
            sa.text(
                "UPDATE cow_feed_allocations SET "
                "feeding_log_id = (SELECT fli.feeding_log_id FROM feeding_log_items fli "
                "WHERE fli.feeding_log_item_id = cow_feed_allocations.feeding_log_item_id), "
                "feed_type_id = (SELECT fli.feed_type_id FROM feeding_log_items fli "
                "WHERE fli.feeding_log_item_id = cow_feed_allocations.feeding_log_item_id), "
                "feeding_date = (SELECT fl.feeding_date FROM feeding_log_items fli "
                "JOIN feeding_logs fl ON fl.feeding_log_id = fli.feeding_log_id "
                "WHERE fli.feeding_log_item_id = cow_feed_allocations.feeding_log_item_id), "
                "shift = (SELECT fl.shift FROM feeding_log_items fli "
                "JOIN feeding_logs fl ON fl.feeding_log_id = fli.feeding_log_id "
                "WHERE fli.feeding_log_item_id = cow_feed_allocations.feeding_log_item_id) "
                "WHERE EXISTS (SELECT 1 FROM feeding_log_items fli "
                "WHERE fli.feeding_log_item_id = cow_feed_allocations.feeding_log_item_id)"
            )
        )
    else:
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

    with op.batch_alter_table("feed_stock_entries") as batch_op:
        batch_op.add_column(sa.Column("supplier_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("supplier_name", sa.String(150), nullable=True))
        batch_op.add_column(
            sa.Column("deficit_flagged", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.create_foreign_key(
            "fk_feed_stock_entries_supplier",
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

    with op.batch_alter_table("feed_stock_entries") as batch_op:
        batch_op.drop_constraint("fk_feed_stock_entries_supplier", type_="foreignkey")
        batch_op.drop_column("deficit_flagged")
        batch_op.drop_column("supplier_name")
        batch_op.drop_column("supplier_id")

    op.drop_index("ix_cow_feed_allocations_feeding_date", table_name="cow_feed_allocations")
    op.drop_index("ix_cow_feed_allocations_feed_type_id", table_name="cow_feed_allocations")
    op.drop_index("ix_cow_feed_allocations_feeding_log_id", table_name="cow_feed_allocations")
    with op.batch_alter_table("cow_feed_allocations") as batch_op:
        batch_op.drop_constraint("fk_cow_feed_allocations_feed_type", type_="foreignkey")
        batch_op.drop_constraint("fk_cow_feed_allocations_log", type_="foreignkey")
        batch_op.drop_column("shift")
        batch_op.drop_column("feeding_date")
        batch_op.drop_column("feed_type_id")
        batch_op.drop_column("feeding_log_id")

    with op.batch_alter_table("feeding_log_items") as batch_op:
        batch_op.drop_constraint("fk_feeding_log_items_substituted_for", type_="foreignkey")
        batch_op.drop_column("substituted_for_feed_type_id")
        batch_op.drop_column("leftover_kg")
    op.drop_column("feeding_logs", "status")

    with op.batch_alter_table("ration_rules") as batch_op:
        batch_op.drop_constraint("uq_ration_group_feed_stage", type_="unique")
        batch_op.create_unique_constraint(
            "uq_ration_group_feed",
            ["weight_group_id", "feed_type_id"],
        )

    op.drop_column("feed_types", "dry_matter_pct")
    op.drop_column("feed_types", "feed_category")

    op.drop_column("weight_records", "notes")
    op.drop_column("cows", "weight_recorded_at")
    op.drop_column("cows", "weight_source")
