"""Add weight-group ration rules.

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "ration_rules",
        sa.Column("ration_rule_id", sa.Uuid(), nullable=False),
        sa.Column("weight_group_id", sa.Uuid(), nullable=False),
        sa.Column("feed_type_id", sa.Uuid(), nullable=False),
        sa.Column("daily_kg_per_cow", sa.Numeric(10, 3), nullable=False),
        sa.Column("extra_kg_per_milk_litre", sa.Numeric(10, 3), nullable=False),
        sa.Column("milk_threshold_litres", sa.Numeric(10, 3), nullable=False),
        sa.Column("stage", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.Uuid()),
        sa.Column("updated_by", sa.Uuid()),
        sa.PrimaryKeyConstraint("ration_rule_id"),
        sa.ForeignKeyConstraint(["weight_group_id"], ["cow_weight_groups.weight_group_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["feed_type_id"], ["feed_types.feed_type_id"], ondelete="CASCADE"),
        sa.UniqueConstraint("weight_group_id", "feed_type_id", name="uq_ration_group_feed"),
    )

def downgrade() -> None:
    op.drop_table("ration_rules")
