"""Digital twin: zones, racks, bins, product_slots, order_items_projection and category_rules (T-009).

Only new, empty tables; nothing existing changes. Downgrade drops exactly these six tables.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def shape() -> list[sa.Column]:
    return [sa.Column(name, sa.Integer(), nullable=False) for name in ("x", "y", "w", "h")]


def upgrade() -> None:
    # One zone per category.
    op.create_table(
        "zones",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        *shape(),
        sa.UniqueConstraint("name", name="uq_zones_name"),
        sa.UniqueConstraint("category", name="uq_zones_category"),
    )
    op.create_table(
        "racks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("zone_id", sa.BigInteger(), sa.ForeignKey("zones.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        *shape(),
        sa.UniqueConstraint("zone_id", "name", name="uq_racks_zone_name"),
    )
    op.create_table(
        "bins",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("rack_id", sa.BigInteger(), sa.ForeignKey("racks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        *shape(),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.UniqueConstraint("rack_id", "name", name="uq_bins_rack_name"),
        sa.CheckConstraint("capacity > 0", name="ck_bins_capacity_positive"),
    )
    # One bin per product (D-043); no foreign key to stock_projection, a slot can come before the first stock event.
    op.create_table(
        "product_slots",
        sa.Column("product_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("bin_id", sa.BigInteger(), sa.ForeignKey("bins.id", ondelete="CASCADE"), nullable=False),
        sa.Column("low_stock_threshold", sa.Integer(), nullable=True),
        sa.CheckConstraint("low_stock_threshold >= 0", name="ck_product_slots_threshold_not_negative"),
    )
    op.create_table(
        "order_items_projection",
        sa.Column("order_id", sa.Text(), primary_key=True),
        sa.Column("product_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.CheckConstraint("qty > 0", name="ck_order_items_qty_positive"),
    )
    op.create_index("ix_order_items_projection_product", "order_items_projection", ["product_id"])
    # Simulated product to category mapping (D-044); keywords lowercase and never empty.
    op.create_table(
        "category_rules",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("keyword", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.UniqueConstraint("keyword", name="uq_category_rules_keyword"),
        sa.CheckConstraint("keyword = lower(keyword) AND keyword <> ''", name="ck_category_rules_keyword_lowercase"),
    )


def downgrade() -> None:
    op.drop_table("category_rules")
    op.drop_index("ix_order_items_projection_product", table_name="order_items_projection")
    op.drop_table("order_items_projection")
    op.drop_table("product_slots")
    op.drop_table("bins")
    op.drop_table("racks")
    op.drop_table("zones")
