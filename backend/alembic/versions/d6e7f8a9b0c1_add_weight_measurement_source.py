"""Record whether a cow weight came from a scale, tape, or estimate.

Revision ID: d6e7f8a9b0c1
Revises: d5e6f7a8b9c0
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d6e7f8a9b0c1"
down_revision: Union[str, Sequence[str], None] = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("weight_records", sa.Column("source", sa.String(20), nullable=False, server_default="estimate"))


def downgrade() -> None:
    op.drop_column("weight_records", "source")
