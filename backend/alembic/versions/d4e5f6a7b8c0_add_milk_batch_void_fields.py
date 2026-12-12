"""Add void fields to milk_production_batches.

Revision ID: d4e5f6a7b8c0
Revises: c3d4e5f6a7b9
Create Date: 2026-12-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4e5f6a7b8c0"
down_revision: Union[str, Sequence[str], None] = "c3d4e5f6a7b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "milk_production_batches",
        sa.Column("is_void", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "milk_production_batches",
        sa.Column("void_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "milk_production_batches",
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "milk_production_batches",
        sa.Column("voided_by", sa.Uuid(as_uuid=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("milk_production_batches", "voided_by")
    op.drop_column("milk_production_batches", "voided_at")
    op.drop_column("milk_production_batches", "void_reason")
    op.drop_column("milk_production_batches", "is_void")
