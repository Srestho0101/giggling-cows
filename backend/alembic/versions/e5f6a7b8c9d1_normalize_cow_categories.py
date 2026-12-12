"""Normalize legacy cow category values to canonical taxonomy.

Revision ID: e5f6a7b8c9d1
Revises: d4e5f6a7b8c0
Create Date: 2026-12-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e5f6a7b8c9d1"
down_revision: Union[str, Sequence[str], None] = "d4e5f6a7b8c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Backfill cow_type from legacy category values when cow_type is currently blank
    op.execute(
        sa.text(
            """
            UPDATE cows
            SET cow_type = CASE
                WHEN LOWER(TRIM(category)) IN ('heifer') THEN 'Heifer'
                WHEN LOWER(TRIM(category)) IN ('heifer calf') THEN 'Heifer Calf'
                WHEN LOWER(TRIM(category)) IN ('gaavi', 'milking cow', 'cow') THEN 'Cow'
                WHEN LOWER(TRIM(category)) IN ('bull') THEN 'Bull'
                WHEN LOWER(TRIM(category)) IN ('bull calf') THEN 'Bull Calf'
                WHEN LOWER(TRIM(category)) IN ('ox') THEN 'Ox'
                ELSE cow_type
            END
            WHERE cow_type IS NULL OR TRIM(cow_type) = ''
            """
        )
    )

    # Map legacy category values to canonical ('dairy', 'beef', 'duel-purpose')
    op.execute(
        sa.text(
            """
            UPDATE cows
            SET category = CASE
                WHEN LOWER(TRIM(category)) IN ('dairy', 'milking cow', 'gaavi', 'heifer', 'heifer calf', 'cow') THEN 'dairy'
                WHEN LOWER(TRIM(category)) IN ('beef', 'bull', 'bull calf', 'ox') THEN 'beef'
                WHEN LOWER(TRIM(category)) IN ('duel-purpose', 'dual-purpose', 'dual purpose') THEN 'duel-purpose'
                ELSE 'dairy'
            END
            WHERE LOWER(TRIM(category)) NOT IN ('dairy', 'beef', 'duel-purpose')
               OR category != LOWER(TRIM(category))
            """
        )
    )


def downgrade() -> None:
    # Data normalization is one-way; canonical categories remain valid.
    pass
