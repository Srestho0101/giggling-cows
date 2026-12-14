"""Add append-only field history for feeding record corrections.

Revision ID: a1b2c3d4e5f6
Revises: f6a7b8c9d0e2
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "f6a7b8c9d0e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "feeding_record_change_events",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("feeding_id", sa.Uuid(), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_email", sa.String(length=320), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index("ix_feeding_record_change_events_feeding_id", "feeding_record_change_events", ["feeding_id"])


def downgrade() -> None:
    op.drop_index("ix_feeding_record_change_events_feeding_id", table_name="feeding_record_change_events")
    op.drop_table("feeding_record_change_events")
