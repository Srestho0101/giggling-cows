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
    cows = sa.table(
        "cows",
        sa.column("cow_id", sa.Uuid()),
        sa.column("status", sa.String()),
        sa.column("gives_milk", sa.Boolean()),
        sa.column("milking_sessions", sa.JSON()),
        sa.column("sold_date", sa.Date()),
        sa.column("sale_price", sa.Numeric()),
        sa.column("buyer_name", sa.String()),
        sa.column("buyer_phone", sa.String()),
    )
    lines = sa.table(
        "sales_invoice_lines",
        sa.column("invoice_id", sa.Uuid()),
        sa.column("cow_id", sa.Uuid()),
        sa.column("item_type", sa.String()),
        sa.column("line_total", sa.Numeric()),
    )
    invoices = sa.table(
        "sales_invoices",
        sa.column("invoice_id", sa.Uuid()),
        sa.column("customer_id", sa.Uuid()),
        sa.column("invoice_date", sa.Date()),
        sa.column("created_at", sa.DateTime()),
        sa.column("status", sa.String()),
    )
    customers = sa.table(
        "customers",
        sa.column("customer_id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("phone", sa.String()),
    )
    sold_invoices = (
        lines.join(invoices, lines.c.invoice_id == invoices.c.invoice_id)
        .join(customers, invoices.c.customer_id == customers.c.customer_id)
    )

    def latest_invoice(column):
        return (
            sa.select(column)
            .select_from(sold_invoices)
            .where(
                lines.c.cow_id == cows.c.cow_id,
                lines.c.item_type == "animal",
                invoices.c.status.in_(("issued", "partially_paid", "paid")),
            )
            .order_by(invoices.c.invoice_date.desc(), invoices.c.created_at.desc())
            .limit(1)
            .correlate(cows)
            .scalar_subquery()
        )

    has_matching_invoice = (
        sa.select(1)
        .select_from(sold_invoices)
        .where(
            lines.c.cow_id == cows.c.cow_id,
            lines.c.item_type == "animal",
            invoices.c.status.in_(("issued", "partially_paid", "paid")),
        )
        .correlate(cows)
        .exists()
    )
    op.execute(
        sa.update(cows)
        .where(
            has_matching_invoice,
            sa.or_(cows.c.status != "sold", cows.c.gives_milk.is_(True)),
        )
        .values(
            status="sold",
            gives_milk=False,
            milking_sessions=sa.cast(sa.literal("[]"), sa.JSON()),
            sold_date=sa.func.coalesce(cows.c.sold_date, latest_invoice(invoices.c.invoice_date)),
            sale_price=sa.func.coalesce(cows.c.sale_price, latest_invoice(lines.c.line_total)),
            buyer_name=sa.func.coalesce(cows.c.buyer_name, latest_invoice(customers.c.name)),
            buyer_phone=sa.func.coalesce(cows.c.buyer_phone, latest_invoice(customers.c.phone)),
        )
    )


def downgrade() -> None:
    pass
