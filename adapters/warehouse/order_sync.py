"""Copy order details and items from System 1's order reads into the projections (D-046, D-048, D-050).

    python -m adapters.warehouse.order_sync

Reads the orders changed since sync_state's mark, then each order's detail. Per order, in one transaction: the
three detail columns are always written, the status only when System 1's updated_at is newer than WI's (the same
rule as events, D-024), and the order's items are replaced. The mark moves, only when the whole run had no error, to
the newest updated_at read but never past the time the run started, so an order created or changed while the run
reads is read next time (D-052). Each run reads from OVERLAP before the mark, in case System 1's clock runs behind
WI's; orders read twice change nothing. A full replay deletes the mark, so the next run reads every order again.
"""

import asyncio
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from adapters.warehouse.projections.tables import orders_projection, sync_state
from adapters.warehouse.read_client import OrderDetail, OrderSummary, ReadClient, ReadUnavailable
from adapters.warehouse.twin.tables import order_items_projection
from core.config import Settings

SYNC_NAME = "orders"
# An order System 1 gives no time for counts as the oldest, so any event about it wins.
OLDEST = datetime(1970, 1, 1, tzinfo=UTC)
# How far before the mark each run starts reading (D-052).
OVERLAP = timedelta(minutes=5)


class OrderReader(Protocol):
    def list_orders(self, updated_since: datetime | None = None): ...

    async def get_order(self, order_id: str) -> OrderDetail | None: ...


@dataclass(frozen=True)
class SyncResult:
    orders: int
    skipped: int
    mark: datetime | None


async def read_mark(engine: AsyncEngine) -> datetime | None:
    async with engine.connect() as conn:
        query = select(sync_state.c.last_updated_at).where(sync_state.c.name == SYNC_NAME)
        return (await conn.execute(query)).scalar_one_or_none()


async def write_order(conn: AsyncConnection, order: OrderDetail) -> None:
    updated_at = order.updated_at or OLDEST
    statement = insert(orders_projection).values(
        order_id=order.order_id,
        status=order.status,
        updated_at=updated_at,
        source_company=order.source_company,
        reference=order.reference,
        assigned_operator_id=order.assigned_operator_id,
    )
    newer = orders_projection.c.updated_at < statement.excluded.updated_at
    await conn.execute(
        statement.on_conflict_do_update(
            index_elements=[orders_projection.c.order_id],
            set_={
                "source_company": statement.excluded.source_company,
                "reference": statement.excluded.reference,
                "assigned_operator_id": statement.excluded.assigned_operator_id,
                "status": case((newer, statement.excluded.status), else_=orders_projection.c.status),
                "updated_at": func.greatest(orders_projection.c.updated_at, statement.excluded.updated_at),
            },
        )
    )
    await conn.execute(order_items_projection.delete().where(order_items_projection.c.order_id == order.order_id))
    # The same product twice in one order becomes one row (the key is order and product).
    quantities = Counter()
    for item in order.items:
        quantities[item.product_id] += item.qty
    if quantities:
        rows = [{"order_id": order.order_id, "product_id": p, "qty": q} for p, q in sorted(quantities.items())]
        await conn.execute(order_items_projection.insert(), rows)


async def write_mark(engine: AsyncEngine, mark: datetime) -> None:
    statement = insert(sync_state).values(name=SYNC_NAME, last_updated_at=mark)
    newest = func.greatest(sync_state.c.last_updated_at, statement.excluded.last_updated_at)
    async with engine.begin() as conn:
        await conn.execute(
            statement.on_conflict_do_update(index_elements=[sync_state.c.name], set_={"last_updated_at": newest})
        )


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def sync_orders(engine: AsyncEngine, reader: OrderReader, now: Callable[[], datetime] = _utc_now) -> SyncResult:
    """One run; ReadUnavailable stops it and leaves the mark where it was (orders written so far stay)."""
    started = now()
    mark = await read_mark(engine)
    since = None if mark is None else mark - OVERLAP
    newest = None
    written = skipped = 0
    summaries: list[OrderSummary] = [summary async for summary in reader.list_orders(updated_since=since)]
    for summary in summaries:
        detail = await reader.get_order(summary.order_id)
        if detail is None:
            skipped += 1
            continue
        async with engine.begin() as conn:
            await write_order(conn, detail)
        written += 1
        if detail.updated_at is not None and (newest is None or detail.updated_at > newest):
            newest = detail.updated_at
    if newest is not None:
        candidate = min(newest, started)
        if mark is None or candidate > mark:
            mark = candidate
            await write_mark(engine, mark)
    return SyncResult(orders=written, skipped=skipped, mark=mark)


async def main() -> int:
    engine = create_async_engine(Settings().sqlalchemy_url())
    client = ReadClient.from_settings()
    try:
        result = await sync_orders(engine, client)
    except ReadUnavailable as exc:
        print(f"order sync stopped, mark unchanged: {exc}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()
        await engine.dispose()
    print(f"order sync: {result.orders} orders written, {result.skipped} skipped, mark {result.mark}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
