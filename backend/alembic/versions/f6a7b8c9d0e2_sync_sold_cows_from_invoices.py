"""Sync cow sold status and milking flag from completed/issued animal sale invoices.

Revision ID: f6a7b8c9d0e2
Revises: e5f6a7b8c9d1
Create Date: 2026-12-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6a7b8c9d0e2"
down_revision: Union[str, Sequence[str], None] = "e5f6a7b8c9d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE cows
            SET
                status = 'sold',
                gives_milk = FALSE,
                milking_sessions = '[]'::json,
                sold_date = COALESCE(cows.sold_date, inv_match.invoice_date),
                sale_price = COALESCE(cows.sale_price, inv_match.line_total),
                buyer_name = COALESCE(cows.buyer_name, inv_match.customer_name),
                buyer_phone = COALESCE(cows.buyer_phone, inv_match.customer_phone)
            FROM (
                SELECT DISTINCT ON (l.cow_id)
                    l.cow_id,
                    i.invoice_date,
                    l.line_total,
                    c.name AS customer_name,
                    c.phone AS customer_phone
                FROM sales_invoice_lines l
                JOIN sales_invoices i ON i.invoice_id = l.invoice_id
                JOIN customers c ON c.customer_id = i.customer_id
                WHERE l.item_type = 'animal'
                  AND l.cow_id IS NOT NULL
                  AND i.status IN ('issued', 'partially_paid', 'paid')
                ORDER BY l.cow_id, i.invoice_date DESC, i.created_at DESC
            ) AS inv_match
            WHERE cows.cow_id = inv_match.cow_id
              AND (cows.status != 'sold' OR cows.gives_milk = TRUE)
            """
        )
    )


def downgrade() -> None:
    pass
