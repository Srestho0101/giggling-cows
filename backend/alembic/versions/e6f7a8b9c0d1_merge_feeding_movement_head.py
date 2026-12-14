"""Merge feeding ledger work with the current application migrations.

Revision ID: e6f7a8b9c0d1
Revises: d7e8f9a0b1c2, 1bccd639e3e0
"""
from typing import Sequence, Union

revision: str = "e6f7a8b9c0d1"
down_revision: Union[str, Sequence[str], None] = ("d7e8f9a0b1c2", "1bccd639e3e0")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
