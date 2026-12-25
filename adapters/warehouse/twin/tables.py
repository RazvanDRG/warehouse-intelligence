"""Digital twin of the warehouse, built in WI because System 1 has no zones or racks (architecture section 5).

The layout and the category mapping are simulated and declared as such in the README. Schema changes go
through an Alembic migration (0004).
"""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    text,
)

from core.db.tables import metadata


def shape() -> list[Column]:
    """Position and size on the map, in map units."""
    return [Column(name, Integer, nullable=False) for name in ("x", "y", "w", "h")]


# One zone per category (Fresh, Dairy chilled, Ambient, Household, Beverages heavy, Dispatch).
zones = Table(
    "zones",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("name", Text, nullable=False),
    Column("category", Text, nullable=False),
    *shape(),
    UniqueConstraint("name", name="uq_zones_name"),
    UniqueConstraint("category", name="uq_zones_category"),
)

racks = Table(
    "racks",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("zone_id", BigInteger, ForeignKey("zones.id", ondelete="CASCADE"), nullable=False),
    Column("name", Text, nullable=False),
    *shape(),
    UniqueConstraint("zone_id", "name", name="uq_racks_zone_name"),
)

bins = Table(
    "bins",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("rack_id", BigInteger, ForeignKey("racks.id", ondelete="CASCADE"), nullable=False),
    Column("name", Text, nullable=False),
    *shape(),
    Column("capacity", Integer, nullable=False),
    UniqueConstraint("rack_id", "name", name="uq_bins_rack_name"),
    CheckConstraint("capacity > 0", name="ck_bins_capacity_positive"),
)

# One bin per product (D-043). product_id is System 1's; no foreign key to stock_projection, because a slot can
# be assigned before the first stock event for that product arrives.
product_slots = Table(
    "product_slots",
    metadata,
    Column("product_id", BigInteger, primary_key=True, autoincrement=False),
    # A bin that holds products cannot be deleted (D-055, migration 0006).
    Column("bin_id", BigInteger, ForeignKey("bins.id", ondelete="RESTRICT"), nullable=False),
    # Empty means the default threshold from config.
    Column("low_stock_threshold", Integer, nullable=True),
    CheckConstraint("low_stock_threshold >= 0", name="ck_product_slots_threshold_not_negative"),
)

# Products in each order, from System 1's order detail read (Week 3 Tue fills it).
order_items_projection = Table(
    "order_items_projection",
    metadata,
    Column("order_id", Text, primary_key=True),
    Column("product_id", BigInteger, primary_key=True, autoincrement=False),
    Column("qty", Integer, nullable=False),
    CheckConstraint("qty > 0", name="ck_order_items_qty_positive"),
    Index("ix_order_items_projection_product", "product_id"),
)

# Simulated mapping from product to zone category: a keyword in the SKU or name (D-044).
category_rules = Table(
    "category_rules",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("keyword", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("priority", Integer, nullable=False, server_default=text("0")),
    UniqueConstraint("keyword", name="uq_category_rules_keyword"),
    # Matching is case-insensitive, so keywords are stored lowercase and never empty.
    CheckConstraint("keyword = lower(keyword) AND keyword <> ''", name="ck_category_rules_keyword_lowercase"),
)
