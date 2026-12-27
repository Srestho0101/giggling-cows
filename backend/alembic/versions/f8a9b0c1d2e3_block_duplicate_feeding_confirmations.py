"""Block duplicate feeding confirmations by date and shift.

Revision ID: f8a9b0c1d2e3
Revises: f7a8b9c0d1e2
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f8a9b0c1d2e3"
down_revision: Union[str, Sequence[str], None] = "f7a8b9c0d1e2"
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            DELETE FROM feeding_logs
            WHERE feeding_log_id IN (
                SELECT feeding_log_id
                FROM (
                    SELECT feeding_log_id,
                           ROW_NUMBER() OVER (
                               PARTITION BY feeding_date, shift
                               ORDER BY created_at DESC NULLS LAST, feeding_log_id DESC
                           ) AS duplicate_rank
                    FROM feeding_logs
                ) ranked
                WHERE duplicate_rank > 1
            )
            """
        )
    )
    with op.batch_alter_table("feeding_logs") as batch_op:
        batch_op.create_unique_constraint(
            "uq_feeding_log_date_shift",
            ["feeding_date", "shift"],
        )


def downgrade() -> None:
    with op.batch_alter_table("feeding_logs") as batch_op:
        batch_op.drop_constraint(
            "uq_feeding_log_date_shift",
            type_="unique",
        )
