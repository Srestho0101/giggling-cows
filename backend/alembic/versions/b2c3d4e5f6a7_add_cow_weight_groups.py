"""Add configurable cow weight groups.

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "cow_weight_groups",
        sa.Column("weight_group_id", sa.Uuid(), nullable=False),
        sa.Column("name_en", sa.String(100), nullable=False),
        sa.Column("name_bn", sa.String(100), nullable=False),
        sa.Column("min_kg", sa.Numeric(8, 2), nullable=False),
        sa.Column("max_kg", sa.Numeric(8, 2), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_by", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("weight_group_id"),
    )
    groups = [
        ("Calves", "বাছুর", 0, 200, 1),
        ("Heifers & small cattle", "বকনা ও ছোট গরু", 200, 300, 2),
        ("Medium cattle", "মাঝারি গরু", 300, 400, 3),
        ("Large cattle", "বড় গরু", 400, 500, 4),
        ("Heavy cattle", "ভারী গরু", 500, None, 5),
    ]
    import uuid
    for name_en, name_bn, min_kg, max_kg, order in groups:
        op.execute(sa.text("INSERT INTO cow_weight_groups (weight_group_id,name_en,name_bn,min_kg,max_kg,sort_order,is_active,is_archived) VALUES (:id,:en,:bn,:min,:max,:sort,true,false)").bindparams(id=uuid.uuid4(), en=name_en, bn=name_bn, min=min_kg, max=max_kg, sort=order))
    with op.batch_alter_table("cows") as batch_op:
        batch_op.add_column(sa.Column("weight_group_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_cows_weight_group",
            "cow_weight_groups",
            ["weight_group_id"],
            ["weight_group_id"],
        )

def downgrade() -> None:
    with op.batch_alter_table("cows") as batch_op:
        batch_op.drop_constraint("fk_cows_weight_group", type_="foreignkey")
        batch_op.drop_column("weight_group_id")
    op.drop_table("cow_weight_groups")
