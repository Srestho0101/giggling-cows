"""Add standalone simple_cows table.

Revision ID: c3d4e5f6a7b9
Revises: b2c3d4e5f6a8
Create Date: 2026-12-01
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3d4e5f6a7b9"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "simple_cows",
        sa.Column("simple_cow_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("purchase_date", sa.String(length=100), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("weight", sa.String(length=100), nullable=True),
        sa.Column("birth_date", sa.String(length=100), nullable=True),
        sa.Column("color", sa.String(length=120), nullable=True),
        sa.Column("marking", sa.String(length=200), nullable=True),
        sa.Column("breed", sa.String(length=120), nullable=True),
        sa.Column("ownership", sa.String(length=200), nullable=True),
        sa.Column("insemination", sa.Text(), nullable=True),
        sa.Column("child_birth", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("updated_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.PrimaryKeyConstraint("simple_cow_id"),
    )


def downgrade() -> None:
    op.drop_table("simple_cows")
