"""Reads for the warehouse map: zones, one zone's racks and bins, one order's zones, an operator's zones (T-010).

A product's zone follows from its slot: product_slots -> bins -> racks -> zones (D-043). operator_id limits orders
to those assigned to that operator; None means every order (admin, D-049). Only active orders are counted (D-051).

Stock health: a product is out at 0 or less, low up to its own limit or default_limit, else ok; unknown without a
stock number (D-058). A zone has the health of its worst product, and is empty with no products (D-059).

The exact search matches the start of the SKU or of any word in the name, upper and lower case alike (D-065).
"""

import re
from dataclasses import dataclass, field

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import case, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from adapters.warehouse.projections.tables import orders_projection, stock_projection
from adapters.warehouse.twin.tables import bins, order_items_projection, product_slots, racks, zones

# Everything else is still in progress (D-051).
FINISHED_STATUSES = ("SHIPPED", "CANCELLED", "FAILED_RESERVATION")

PICKING = "PICKING"

SHAPE = ("x", "y", "w", "h")

# From best to worst, so the highest rank in a zone is its health.
HEALTH = ("unknown", "ok", "low", "out")
EMPTY = "empty"

# Products listed per search; the zones and the total always cover every match.
SEARCH_LIMIT = 50


class MapSettings(BaseSettings):
    """LOW_STOCK_THRESHOLD: stock from 1 to this is low for a product with no limit of its own (D-058)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    low_stock_threshold: int = Field(default=10, ge=0)


@dataclass(frozen=True)
class ZoneSummary:
    id: int
    name: str
    category: str
    x: int
    y: int
    w: int
    h: int
    product_count: int
    active_order_count: int
    stock_health: str
    has_picking: bool


@dataclass(frozen=True)
class SlotProduct:
    product_id: int
    sku: str | None
    name: str | None
    stock_qty: int | None
    stock_health: str


@dataclass
class BinView:
    id: int
    name: str
    x: int
    y: int
    w: int
    h: int
    capacity: int
    products: list[SlotProduct] = field(default_factory=list)


@dataclass
class RackView:
    id: int
    name: str
    x: int
    y: int
    w: int
    h: int
    bins: list[BinView] = field(default_factory=list)


@dataclass
class ZoneView:
    id: int
    name: str
    category: str
    x: int
    y: int
    w: int
    h: int
    racks: list[RackView] = field(default_factory=list)


@dataclass(frozen=True)
class OrderLine:
    product_id: int
    qty: int
    zone_id: int | None


@dataclass(frozen=True)
class OrderView:
    order_id: str
    status: str
    reference: str | None
    source_company: str | None
    assigned_operator_id: int | None
    items: list[OrderLine]
    zone_ids: list[int]


@dataclass(frozen=True)
class OperatorSummary:
    operator_id: int
    active_order_count: int


@dataclass(frozen=True)
class FoundProduct:
    product_id: int
    sku: str
    name: str
    stock_qty: int
    stock_health: str
    zone_id: int | None
    zone_name: str | None
    rack_name: str | None
    bin_name: str | None


@dataclass(frozen=True)
class SearchView:
    products: list[FoundProduct]
    total: int
    zone_ids: list[int]


def _product_zone():
    """product_id -> zone_id, for every product that has a slot."""
    return (
        select(product_slots.c.product_id, racks.c.zone_id)
        .join(bins, bins.c.id == product_slots.c.bin_id)
        .join(racks, racks.c.id == bins.c.rack_id)
        .subquery("product_zone")
    )


def _health_rank(default_limit: int):
    """The product's place in HEALTH, from its slot and its stock row (which may be missing)."""
    qty = stock_projection.c.stock_qty
    return case(
        (qty.is_(None), HEALTH.index("unknown")),
        (qty <= 0, HEALTH.index("out")),
        (qty <= func.coalesce(product_slots.c.low_stock_threshold, default_limit), HEALTH.index("low")),
        else_=HEALTH.index("ok"),
    )


def _visible(query, operator_id: int | None):
    if operator_id is None:
        return query
    return query.where(orders_projection.c.assigned_operator_id == operator_id)


def _active(query):
    return query.where(orders_projection.c.status.not_in(FINISHED_STATUSES))


async def zone_summaries(conn: AsyncConnection, operator_id: int | None, default_limit: int) -> list[ZoneSummary]:
    product_zone = _product_zone()
    products = (
        select(product_zone.c.zone_id, func.count().label("n"), func.max(_health_rank(default_limit)).label("worst"))
        .join(product_slots, product_slots.c.product_id == product_zone.c.product_id)
        .outerjoin(stock_projection, stock_projection.c.product_id == product_zone.c.product_id)
        .group_by(product_zone.c.zone_id)
        .subquery("products")
    )
    orders = (
        select(
            product_zone.c.zone_id,
            func.count(distinct(order_items_projection.c.order_id)).label("n"),
            func.bool_or(orders_projection.c.status == PICKING).label("picking"),
        )
        .join(order_items_projection, order_items_projection.c.product_id == product_zone.c.product_id)
        .join(orders_projection, orders_projection.c.order_id == order_items_projection.c.order_id)
    )
    orders = _visible(_active(orders), operator_id).group_by(product_zone.c.zone_id).subquery("orders")
    query = (
        select(
            zones,
            func.coalesce(products.c.n, 0).label("product_count"),
            func.coalesce(orders.c.n, 0).label("active_order_count"),
            func.coalesce(orders.c.picking, False).label("has_picking"),
            products.c.worst,
        )
        .outerjoin(products, products.c.zone_id == zones.c.id)
        .outerjoin(orders, orders.c.zone_id == zones.c.id)
        .order_by(zones.c.id)
    )
    rows = (await conn.execute(query)).mappings().all()
    summaries = []
    for row in rows:
        values = dict(row)
        worst = values.pop("worst")
        summaries.append(ZoneSummary(**values, stock_health=EMPTY if worst is None else HEALTH[worst]))
    return summaries


async def zone_detail(conn: AsyncConnection, zone_id: int, default_limit: int) -> ZoneView | None:
    zone = (await conn.execute(select(zones).where(zones.c.id == zone_id))).mappings().first()
    if zone is None:
        return None
    view = ZoneView(**zone)
    rack_rows = (await conn.execute(select(racks).where(racks.c.zone_id == zone_id).order_by(racks.c.id))).mappings()
    by_rack = {}
    for row in rack_rows:
        rack = RackView(id=row["id"], name=row["name"], **{k: row[k] for k in SHAPE})
        by_rack[rack.id] = rack
        view.racks.append(rack)
    if not by_rack:
        return view
    bin_query = select(bins).where(bins.c.rack_id.in_(by_rack)).order_by(bins.c.id)
    by_bin = {}
    for row in (await conn.execute(bin_query)).mappings():
        item = BinView(id=row["id"], name=row["name"], capacity=row["capacity"], **{k: row[k] for k in SHAPE})
        by_bin[item.id] = item
        by_rack[row["rack_id"]].bins.append(item)
    if not by_bin:
        return view
    # A slot can exist before the first stock event for its product, so the stock columns may be empty.
    product_query = (
        select(
            product_slots.c.bin_id,
            product_slots.c.product_id,
            stock_projection.c.sku,
            stock_projection.c.name,
            stock_projection.c.stock_qty,
            _health_rank(default_limit).label("health"),
        )
        .outerjoin(stock_projection, stock_projection.c.product_id == product_slots.c.product_id)
        .where(product_slots.c.bin_id.in_(by_bin))
        .order_by(product_slots.c.product_id)
    )
    for row in (await conn.execute(product_query)).mappings():
        by_bin[row["bin_id"]].products.append(
            SlotProduct(
                product_id=row["product_id"],
                sku=row["sku"],
                name=row["name"],
                stock_qty=row["stock_qty"],
                stock_health=HEALTH[row["health"]],
            )
        )
    return view


async def order_view(conn: AsyncConnection, order_id: str, operator_id: int | None) -> OrderView | None:
    """None when the order is unknown or not visible to this operator (both answer 404, D-049)."""
    query = _visible(select(orders_projection).where(orders_projection.c.order_id == order_id), operator_id)
    order = (await conn.execute(query)).mappings().first()
    if order is None:
        return None
    product_zone = _product_zone()
    lines = (
        await conn.execute(
            select(order_items_projection.c.product_id, order_items_projection.c.qty, product_zone.c.zone_id)
            .outerjoin(product_zone, product_zone.c.product_id == order_items_projection.c.product_id)
            .where(order_items_projection.c.order_id == order_id)
            .order_by(order_items_projection.c.product_id)
        )
    ).all()
    items = [OrderLine(product_id=p, qty=q, zone_id=z) for p, q, z in lines]
    return OrderView(
        order_id=order["order_id"],
        status=order["status"],
        reference=order["reference"],
        source_company=order["source_company"],
        assigned_operator_id=order["assigned_operator_id"],
        items=items,
        zone_ids=sorted({line.zone_id for line in items if line.zone_id is not None}),
    )


async def route_zones(conn: AsyncConnection, operator_id: int) -> list[int]:
    """The zones holding products of the operator's active orders, by zone id (nearest neighbor comes Friday)."""
    product_zone = _product_zone()
    query = (
        select(distinct(product_zone.c.zone_id))
        .join(order_items_projection, order_items_projection.c.product_id == product_zone.c.product_id)
        .join(orders_projection, orders_projection.c.order_id == order_items_projection.c.order_id)
    )
    query = _visible(_active(query), operator_id)
    return sorted((await conn.execute(query)).scalars().all())


async def operator_summaries(conn: AsyncConnection, operator_id: int | None) -> list[OperatorSummary]:
    """Operators with active orders, by id; one with none is left out."""
    assigned = orders_projection.c.assigned_operator_id
    query = select(assigned, func.count()).where(assigned.is_not(None)).group_by(assigned).order_by(assigned)
    rows = (await conn.execute(_visible(_active(query), operator_id))).all()
    return [OperatorSummary(operator_id=found, active_order_count=n) for found, n in rows]


def _matches(text: str):
    """re.escape makes every special character plain text, for Postgres patterns too."""
    literal = re.escape(text)
    return or_(
        stock_projection.c.sku.regexp_match(f"^{literal}", flags="i"),
        stock_projection.c.name.regexp_match(f"(^|[^[:alnum:]]){literal}", flags="i"),
    )


async def search_products(conn: AsyncConnection, text: str, default_limit: int) -> SearchView:
    """A product with no slot is found too, without a place."""
    placed = (
        stock_projection.outerjoin(product_slots, product_slots.c.product_id == stock_projection.c.product_id)
        .outerjoin(bins, bins.c.id == product_slots.c.bin_id)
        .outerjoin(racks, racks.c.id == bins.c.rack_id)
        .outerjoin(zones, zones.c.id == racks.c.zone_id)
    )
    per_zone = select(zones.c.id, func.count()).select_from(placed).where(_matches(text)).group_by(zones.c.id)
    counts = {zone_id: n for zone_id, n in (await conn.execute(per_zone)).all()}
    query = (
        select(
            stock_projection.c.product_id,
            stock_projection.c.sku,
            stock_projection.c.name,
            stock_projection.c.stock_qty,
            _health_rank(default_limit).label("health"),
            zones.c.id.label("zone_id"),
            zones.c.name.label("zone_name"),
            racks.c.name.label("rack_name"),
            bins.c.name.label("bin_name"),
        )
        .select_from(placed)
        .where(_matches(text))
        .order_by(stock_projection.c.sku, stock_projection.c.product_id)
        .limit(SEARCH_LIMIT)
    )
    products = []
    for row in (await conn.execute(query)).mappings():
        values = dict(row)
        stock_health = HEALTH[values.pop("health")]
        products.append(FoundProduct(**values, stock_health=stock_health))
    return SearchView(
        products=products,
        total=sum(counts.values()),
        zone_ids=sorted(zone_id for zone_id in counts if zone_id is not None),
    )
