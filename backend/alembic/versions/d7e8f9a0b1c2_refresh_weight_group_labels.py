"""Refresh seeded weight group labels where an older seed revision was applied.

Revision ID: d7e8f9a0b1c2
Revises: d6e7f8a9b0c1
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d7e8f9a0b1c2"
down_revision: Union[str, Sequence[str], None] = "d6e7f8a9b0c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    groups = [
        ("Calves", "বাছুর", 0, 200),
        ("Heifers & small cattle", "বকনা ও ছোট গরু", 200, 300),
        ("Medium cattle", "মাঝারি গরু", 300, 400),
        ("Large cattle", "বড় গরু", 400, 500),
        ("Heavy cattle", "ভারী গরু", 500, None),
    ]
    for en, bn, min_kg, max_kg in groups:
        query = sa.text(
            "UPDATE cow_weight_groups SET name_en = :en, name_bn = :bn "
            "WHERE min_kg = :min_kg AND ((max_kg = :max_kg) OR (max_kg IS NULL AND :max_kg IS NULL))"
        )
        op.execute(query.bindparams(en=en, bn=bn, min_kg=min_kg, max_kg=max_kg))


def downgrade() -> None:
    pass
