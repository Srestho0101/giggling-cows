"""merge multiple heads

Revision ID: 1bccd639e3e0
Revises: 16a44a4f8128, b2c3d4e5f6a7
Create Date: 2026-12-14 03:17:05.810223

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1bccd639e3e0'
down_revision: Union[str, Sequence[str], None] = ('16a44a4f8128', 'b2c3d4e5f6a7')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
