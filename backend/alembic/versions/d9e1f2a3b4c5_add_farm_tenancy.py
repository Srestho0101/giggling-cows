"""add farm tenancy

Revision ID: d9e1f2a3b4c5
Revises: f8a9b0c1d2e3
Create Date: 2026-12-27
"""

import uuid

from alembic import op
import sqlalchemy as sa


revision = "d9e1f2a3b4c5"
down_revision = "f8a9b0c1d2e3"
branch_labels = None
depends_on = None

DEFAULT_FARM_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

TENANT_TABLES = (
    "warehouses",
    "suppliers",
    "cow_weight_groups",
    "cows",
    "cow_warehouse_histories",
    "weight_records",
    "market_prices",
    "purchase_evaluations",
    "expense_categories",
    "feed_types",
    "ration_rules",
    "feeding_logs",
    "feeding_log_items",
    "cow_feed_allocations",
    "feed_stock_movements",
    "feed_stock_entries",
    "feeding_records",
    "expenses",
    "workers",
    "worker_attendances",
    "salary_payments",
    "worker_advances",
    "mill_charges",
    "health_records",
    "sires",
    "breeding_records",
    "pregnancies",
    "pregnancy_reports",
    "calving_events",
    "milk_productions",
    "milk_production_batches",
    "customers",
    "sales_invoices",
    "sales_invoice_lines",
    "sale_payments",
    "safe_data_operation_events",
    "feeding_record_change_events",
    "feeding_log_change_events",
    "simple_cows",
)


def upgrade() -> None:
    op.create_table(
        "farms",
        sa.Column("farm_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("contact", sa.String(length=255), nullable=True),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("timezone", sa.String(length=50), nullable=False, server_default="UTC"),
        sa.Column("currency", sa.String(length=10), nullable=False, server_default="BDT"),
        sa.Column("lifecycle_state", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("farm_id"),
    )

    op.create_table(
        "farm_memberships",
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("farm_id", sa.Uuid(), nullable=False),
        sa.Column("user_subject", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False),
        sa.Column("invitation_state", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.farm_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("membership_id"),
        sa.UniqueConstraint("user_subject", name="uq_farm_membership_user_subject"),
    )
    op.create_index("ix_farm_memberships_farm_id", "farm_memberships", ["farm_id"])
    op.create_index("ix_farm_memberships_user_subject", "farm_memberships", ["user_subject"])

    op.execute(
        sa.text(
            "INSERT INTO farms (farm_id, name, timezone, currency, lifecycle_state) "
            "VALUES (:farm_id, 'Giggling Cows', 'UTC', 'BDT', 'active')"
        ).bindparams(
            sa.bindparam(
                "farm_id",
                value=DEFAULT_FARM_ID,
                type_=sa.Uuid(),
            )
        )
    )

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for table_name in TENANT_TABLES:
        if table_name not in existing_tables:
            continue
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.add_column(sa.Column("farm_id", sa.Uuid(), nullable=True))
            batch_op.create_index(
                f"ix_{table_name}_farm_id",
                ["farm_id"],
                unique=False,
            )

        op.execute(
            sa.text(
                f'UPDATE "{table_name}" SET farm_id = :farm_id '
                "WHERE farm_id IS NULL"
            ).bindparams(
                sa.bindparam(
                    "farm_id",
                    value=DEFAULT_FARM_ID,
                    type_=sa.Uuid(),
                )
            )
        )

        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column("farm_id", existing_type=sa.Uuid(), nullable=False)
            batch_op.create_foreign_key(
                f"fk_{table_name}_farm_id",
                "farms",
                ["farm_id"],
                ["farm_id"],
                ondelete="RESTRICT",
            )

    tenant_tables = set(TENANT_TABLES) & existing_tables
    primary_keys = {}
    for table_name in tenant_tables:
        columns = inspector.get_pk_constraint(table_name).get("constrained_columns") or []
        if len(columns) == 1:
            primary_keys[table_name] = columns[0]
            with op.batch_alter_table(table_name) as batch_op:
                batch_op.create_unique_constraint(
                    f"uq_{table_name}_farm_pk",
                    ["farm_id", columns[0]],
                )

    for table_name in tenant_tables:
        foreign_keys = inspector.get_foreign_keys(table_name)
        tenant_references = [
            foreign_key
            for foreign_key in foreign_keys
            if foreign_key.get("referred_table") in primary_keys
            and foreign_key.get("constrained_columns")
            and foreign_key.get("referred_columns")
        ]
        for fk_index, foreign_key in enumerate(tenant_references):
            local_columns = foreign_key["constrained_columns"]
            remote_columns = foreign_key["referred_columns"]
            with op.batch_alter_table(table_name) as batch_op:
                batch_op.create_foreign_key(
                    f"fk_tenant_{table_name}_{fk_index}",
                    foreign_key["referred_table"],
                    ["farm_id", *local_columns],
                    ["farm_id", *remote_columns],
                    ondelete=foreign_key.get("options", {}).get("ondelete"),
                )

    if "cows" in tenant_tables:
        with op.batch_alter_table("cows") as batch_op:
            batch_op.create_unique_constraint(
                "uq_cows_farm_tag_number",
                ["farm_id", "current_tag_number"],
            )

    if "sales_invoices" in tenant_tables:
        with op.batch_alter_table("sales_invoices") as batch_op:
            batch_op.drop_index("ix_sales_invoices_invoice_number")
            batch_op.create_index(
                "ix_sales_invoices_invoice_number",
                ["invoice_number"],
                unique=False,
            )
            batch_op.create_unique_constraint(
                "uq_sales_invoices_farm_invoice_number",
                ["farm_id", "invoice_number"],
            )

    if "worker_attendances" in tenant_tables:
        with op.batch_alter_table("worker_attendances") as batch_op:
            batch_op.drop_constraint(
                "unique_worker_daily_attendance",
                type_="unique",
            )
            batch_op.create_unique_constraint(
                "uq_worker_attendance_farm_worker_date",
                ["farm_id", "worker_id", "attendance_date"],
            )

    if "feeding_logs" in tenant_tables:
        with op.batch_alter_table("feeding_logs") as batch_op:
            batch_op.drop_constraint(
                "uq_feeding_log_date_shift",
                type_="unique",
            )
            batch_op.create_unique_constraint(
                "uq_feeding_log_farm_date_shift",
                ["farm_id", "feeding_date", "shift"],
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    tenant_tables = set(TENANT_TABLES) & existing_tables
    # Tenant composite foreign keys depend on the composite primary-key
    # constraints below. Drop all of them before dropping any farm-scoped
    # uniqueness constraints, regardless of table order.
    for table_name in reversed(TENANT_TABLES):
        if table_name not in tenant_tables:
            continue
        for fk in inspector.get_foreign_keys(table_name):
            if fk.get("name", "").startswith("fk_tenant_"):
                with op.batch_alter_table(table_name) as batch_op:
                    batch_op.drop_constraint(fk["name"], type_="foreignkey")

    if "feeding_logs" in tenant_tables:
        with op.batch_alter_table("feeding_logs") as batch_op:
            batch_op.drop_constraint("uq_feeding_log_farm_date_shift", type_="unique")
            batch_op.create_unique_constraint(
                "uq_feeding_log_date_shift",
                ["feeding_date", "shift"],
            )
    if "worker_attendances" in tenant_tables:
        with op.batch_alter_table("worker_attendances") as batch_op:
            batch_op.drop_constraint(
                "uq_worker_attendance_farm_worker_date",
                type_="unique",
            )
            batch_op.create_unique_constraint(
                "unique_worker_daily_attendance",
                ["worker_id", "attendance_date"],
            )
    if "sales_invoices" in tenant_tables:
        with op.batch_alter_table("sales_invoices") as batch_op:
            batch_op.drop_constraint(
                "uq_sales_invoices_farm_invoice_number",
                type_="unique",
            )
            batch_op.drop_index("ix_sales_invoices_invoice_number")
            batch_op.create_index(
                "ix_sales_invoices_invoice_number",
                ["invoice_number"],
                unique=True,
            )
    if "cows" in tenant_tables:
        with op.batch_alter_table("cows") as batch_op:
            batch_op.drop_constraint("uq_cows_farm_tag_number", type_="unique")

    for table_name in reversed(TENANT_TABLES):
        if table_name not in existing_tables:
            continue
        if f"uq_{table_name}_farm_pk" in {
            constraint.get("name")
            for constraint in inspector.get_unique_constraints(table_name)
        }:
            with op.batch_alter_table(table_name) as batch_op:
                batch_op.drop_constraint(
                    f"uq_{table_name}_farm_pk",
                    type_="unique",
                )
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_constraint(f"fk_{table_name}_farm_id", type_="foreignkey")
            batch_op.drop_index(f"ix_{table_name}_farm_id")
            batch_op.drop_column("farm_id")

    op.drop_index("ix_farm_memberships_user_subject", table_name="farm_memberships")
    op.drop_index("ix_farm_memberships_farm_id", table_name="farm_memberships")
    op.drop_table("farm_memberships")
    op.drop_table("farms")
