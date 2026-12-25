"""Copy every product's stock from System 1's product list into stock_projection (D-057).

    python -m adapters.warehouse.stock_sync

Events only cover products whose stock moved, so this gives every other product a number. The answer carries no
time, so each row gets the time the read started: a number WI already has from a later event is kept (the same
newer-wins rule as events, D-024), and a later event replaces what is written here. All rows are written in one
transaction; when System 1 cannot be read, nothing is. A product System 1 no longer lists keeps its row. A full
replay empties the table: run this again after one.
"""

import asyncio
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from adapters.warehouse.projections.tables import stock_projection
from adapters.warehouse.read_client import Product, ReadClient, ReadUnavailable
from core.config import Settings

# Rows per statement; Postgres allows a limited number of parameters in one.
BATCH_SIZE = 1000


class ProductReader(Protocol):
    async def list_products(self) -> list[Product]: ...


@dataclass(frozen=True)
class StockSyncResult:
    products: int
    written: int


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def _write(conn: AsyncConnection, products: list[Product], read_at: datetime) -> int:
    """Add or replace these rows, except where WI has a newer one; returns how many were written."""
    statement = insert(stock_projection).values(
        [
            {
                "product_id": p.product_id,
                "sku": p.sku,
                "name": p.name,
                "stock_qty": p.stock_qty,
                "updated_at": read_at,
            }
            for p in products
        ]
    )
    statement = statement.on_conflict_do_update(
        index_elements=[stock_projection.c.product_id],
        set_={
            "sku": statement.excluded.sku,
            "name": statement.excluded.name,
            "stock_qty": statement.excluded.stock_qty,
            "updated_at": statement.excluded.updated_at,
        },
        where=stock_projection.c.updated_at < statement.excluded.updated_at,
    ).returning(stock_projection.c.product_id)
    return len((await conn.execute(statement)).all())


async def sync_stock(
    engine: AsyncEngine, reader: ProductReader, now: Callable[[], datetime] = _utc_now
) -> StockSyncResult:
    """One run; ReadUnavailable stops it before anything is written."""
    read_at = now()
    # One row per product: Postgres refuses to update the same row twice in one statement.
    products = list({p.product_id: p for p in await reader.list_products()}.values())
    written = 0
    async with engine.begin() as conn:
        for start in range(0, len(products), BATCH_SIZE):
            written += await _write(conn, products[start : start + BATCH_SIZE], read_at)
    return StockSyncResult(products=len(products), written=written)


async def main() -> int:
    engine = create_async_engine(Settings().sqlalchemy_url())
    client = ReadClient.from_settings()
    try:
        result = await sync_stock(engine, client)
    except ReadUnavailable as exc:
        print(f"stock sync stopped, nothing written: {exc}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()
        await engine.dispose()
    kept = result.products - result.written
    print(f"stock sync: {result.products} products read, {result.written} written, {kept} already newer")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
