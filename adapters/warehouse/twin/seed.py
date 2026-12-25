"""Fill the simulated warehouse layout and give every System 1 product one bin (D-043, D-053 to D-056).

    python -m adapters.warehouse.twin.seed

Safe to run again: only missing zones, racks, bins, rules and products are added. A placed product keeps its bin and
threshold, and an edited rule stays, so it applies only to products placed later. A default rack, bin or rule that was
deleted or renamed counts as missing and comes back; zones are matched by category, so a renamed zone keeps its name.
The products are read first, then everything is written in one transaction: any error leaves the tables as they were.
A product System 1 no longer has keeps its bin.
"""

import asyncio
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from adapters.warehouse.read_client import Product, ReadClient, ReadUnavailable
from adapters.warehouse.twin.layout import CATEGORY_RULES, LAYOUT
from adapters.warehouse.twin.mapping import CategoryRule, category_for
from adapters.warehouse.twin.tables import bins, category_rules, product_slots, racks, zones
from core.config import Settings


class ProductReader(Protocol):
    async def list_products(self) -> list[Product]: ...


class SeedRefused(Exception):
    """The rows in the tables do not fit the layout or the rules (the message says how); nothing is written."""


@dataclass(frozen=True)
class SeedResult:
    placed: int
    kept: int


async def add_missing(conn: AsyncConnection, table, key: str, wanted: list[dict], parent: dict | None = None) -> dict:
    """Insert the rows whose key is not there yet (under parent, when given); returns key -> id for all of them."""
    parent = parent or {}
    query = select(table.c[key], table.c.id).filter_by(**parent)
    known = {found: row_id for found, row_id in await conn.execute(query)}
    for row in wanted:
        if row[key] not in known:
            statement = table.insert().values(**parent, **row).returning(table.c.id)
            known[row[key]] = (await conn.execute(statement)).scalar_one()
    return known


async def write_layout(conn: AsyncConnection) -> None:
    zone_rows = [{"name": zone.name, "category": zone.category, **asdict(zone.box)} for zone in LAYOUT]
    found = {name: category for name, category in await conn.execute(select(zones.c.name, zones.c.category))}
    for zone in LAYOUT:
        # The name is unique too, so the missing zone could not be added next to this one.
        if zone.category not in found.values() and zone.name in found:
            raise SeedRefused(f"zone {zone.name!r} has category {found[zone.name]!r}, expected {zone.category!r}")
    zone_ids = await add_missing(conn, zones, "category", zone_rows)
    for zone in LAYOUT:
        rack_rows = [{"name": rack.name, **asdict(rack.box)} for rack in zone.racks]
        rack_ids = await add_missing(conn, racks, "name", rack_rows, {"zone_id": zone_ids[zone.category]})
        for rack in zone.racks:
            bin_rows = [{"name": b.name, "capacity": b.capacity, **asdict(b.box)} for b in rack.bins]
            await add_missing(conn, bins, "name", bin_rows, {"rack_id": rack_ids[rack.name]})


async def write_rules(conn: AsyncConnection) -> list[CategoryRule]:
    """Add the missing default rules; returns every rule in the table, edited ones included."""
    await add_missing(conn, category_rules, "keyword", [asdict(rule) for rule in CATEGORY_RULES])
    query = select(category_rules.c.keyword, category_rules.c.category, category_rules.c.priority)
    return [CategoryRule(*row) for row in await conn.execute(query)]


async def place_products(conn: AsyncConnection, products: Sequence[Product], rules: list[CategoryRule]) -> SeedResult:
    """One bin for each product without one: the bin of its zone with the fewest products, then the lowest id."""
    placed = set((await conn.execute(select(product_slots.c.product_id))).scalars())
    fill_query = (
        select(zones.c.category, bins.c.id, func.count(product_slots.c.product_id))
        .join(racks, racks.c.zone_id == zones.c.id)
        .join(bins, bins.c.rack_id == racks.c.id)
        .outerjoin(product_slots, product_slots.c.bin_id == bins.c.id)
        .group_by(zones.c.category, bins.c.id)
    )
    fill: dict[str, dict[int, int]] = {}
    for category, bin_id, count in await conn.execute(fill_query):
        fill.setdefault(category, {})[bin_id] = count

    new = sorted((p for p in products if p.product_id not in placed), key=lambda p: p.product_id)
    for product in new:
        category = category_for(product.sku, product.name, rules)
        zone_bins = fill.get(category)
        if not zone_bins:
            raise SeedRefused(f"product {product.product_id} belongs in {category!r}, which has no bins")
        bin_id = min(zone_bins, key=lambda b: (zone_bins[b], b))
        await conn.execute(product_slots.insert().values(product_id=product.product_id, bin_id=bin_id))
        zone_bins[bin_id] += 1
    return SeedResult(placed=len(new), kept=len(products) - len(new))


async def seed_twin(engine: AsyncEngine, reader: ProductReader) -> SeedResult:
    products = await reader.list_products()
    async with engine.begin() as conn:
        await write_layout(conn)
        rules = await write_rules(conn)
        return await place_products(conn, products, rules)


async def main() -> int:
    engine = create_async_engine(Settings().sqlalchemy_url())
    client = ReadClient.from_settings()
    try:
        result = await seed_twin(engine, client)
    except (ReadUnavailable, SeedRefused) as exc:
        print(f"seed stopped, nothing written: {exc}", file=sys.stderr)
        return 1
    except (SQLAlchemyError, OSError) as exc:
        # Only the type: the text can hold the database host or row values.
        print(f"seed stopped, nothing written: database error {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()
        await engine.dispose()
    print(f"seed: {result.placed} products placed, {result.kept} already had a bin")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
