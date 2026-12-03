"""T-010 AC-4: the order sync fills order details and items from System 1's reads (D-046, D-048, D-050)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from adapters.warehouse.order_sync import OVERLAP, SYNC_NAME, sync_orders
from adapters.warehouse.projections.tables import orders_projection, sync_state
from adapters.warehouse.read_client import OrderDetail, OrderItem, OrderSummary, ReadUnavailable
from adapters.warehouse.twin.tables import order_items_projection
from tests.dbsupport import upgraded_and_emptied
from tests.test_projections import run_with_engine

TABLES = (orders_projection, order_items_projection, sync_state)
T1 = datetime(2026, 12, 3, 10, tzinfo=UTC)
T2 = datetime(2026, 12, 3, 11, tzinfo=UTC)
T3 = datetime(2026, 12, 3, 12, tzinfo=UTC)
# The run's start time; later than every order time unless a test says otherwise.
LATER = datetime(2026, 12, 3, 13, tzinfo=UTC)


def order(order_id="1", status="NEW", updated_at=T2, operator=2, items=((10, 3),), **kw) -> OrderDetail:
    return OrderDetail(
        order_id=order_id,
        status=status,
        reference=kw.get("reference", f"S2-SO-{order_id}"),
        source_company=kw.get("source_company", "System 2 - RetailCo"),
        assigned_operator_id=operator,
        updated_at=updated_at,
        items=tuple(OrderItem(product_id=p, qty=q) for p, q in items),
    )


class FakeReader:
    """Stands in for ReadClient: a fixed list of orders, newest first; records updated_since."""

    def __init__(self, orders: list[OrderDetail], fail_on: str | None = None, fail_list: bool = False):
        self.orders = orders
        self.fail_on = fail_on
        self.fail_list = fail_list
        self.since: list[datetime | None] = []

    async def list_orders(self, updated_since=None):
        self.since.append(updated_since)
        for o in self.orders:
            if updated_since is None or o.updated_at is None or o.updated_at >= updated_since:
                yield OrderSummary(**{k: v for k, v in vars(o).items() if k != "items"})
        if self.fail_list:
            raise ReadUnavailable("page 2 failed")

    async def get_order(self, order_id):
        if order_id == self.fail_on:
            raise ReadUnavailable("System 1 down")
        return next((o for o in self.orders if o.order_id == order_id), None)


@pytest.fixture
def db_url():
    return upgraded_and_emptied(TABLES)


async def state(engine) -> dict:
    async with engine.connect() as conn:
        orders = (await conn.execute(select(orders_projection).order_by(orders_projection.c.order_id))).all()
        items = (
            await conn.execute(
                select(order_items_projection).order_by(
                    order_items_projection.c.order_id, order_items_projection.c.product_id
                )
            )
        ).all()
        marks = (await conn.execute(select(sync_state))).all()
    return {
        "orders": [
            (r.order_id, r.status, r.updated_at, r.source_company, r.reference, r.assigned_operator_id) for r in orders
        ],
        "items": [tuple(r) for r in items],
        "sync_state": [tuple(r) for r in marks],
    }


def sync(url, reader, before=None, now=LATER):
    async def work(engine):
        if before:
            await before(engine)
        result = await sync_orders(engine, reader, now=lambda: now)
        return result, await state(engine)

    return run_with_engine(url, work)


def test_fills_details_and_items_and_remembers_the_newest_time(db_url):
    reader = FakeReader([order("2", updated_at=T3, items=((10, 1), (11, 4))), order("1", operator=None)])
    result, s = sync(db_url, reader)
    assert reader.since == [None]
    assert s["orders"] == [
        ("1", "NEW", T2, "System 2 - RetailCo", "S2-SO-1", None),
        ("2", "NEW", T3, "System 2 - RetailCo", "S2-SO-2", 2),
    ]
    assert s["items"] == [("1", 10, 3), ("2", 10, 1), ("2", 11, 4)]
    assert s["sync_state"] == [(SYNC_NAME, T3)]
    assert result.orders == 2


def test_running_twice_gives_the_same_rows_and_reads_only_newer_changes(db_url):
    reader = FakeReader([order("1")])
    _, first = sync(db_url, reader)
    _, second = sync(db_url, reader)
    assert first == second
    # The second run reads again from a little before the mark, in case System 1's clock runs behind (D-052).
    assert reader.since == [None, T2 - OVERLAP]


def test_the_items_of_an_order_are_replaced(db_url):
    sync(db_url, FakeReader([order("1", items=((10, 3), (11, 1)))]))
    _, s = sync(db_url, FakeReader([order("1", updated_at=T3, items=((12, 5),))]))
    assert s["items"] == [("1", 12, 5)]


def test_the_same_product_twice_in_one_order_is_added_up(db_url):
    _, s = sync(db_url, FakeReader([order("1", items=((10, 3), (10, 2)))]))
    assert s["items"] == [("1", 10, 5)]


def test_an_older_answer_never_overwrites_a_newer_status_but_still_fills_details(db_url):
    async def newer_event(engine):
        async with engine.begin() as conn:
            await conn.execute(orders_projection.insert().values(order_id="1", status="PICKED", updated_at=T3))

    _, s = sync(db_url, FakeReader([order("1", status="NEW", updated_at=T2)]), before=newer_event)
    assert s["orders"] == [("1", "PICKED", T3, "System 2 - RetailCo", "S2-SO-1", 2)]


def test_a_newer_answer_sets_the_status(db_url):
    async def older_event(engine):
        async with engine.begin() as conn:
            await conn.execute(orders_projection.insert().values(order_id="1", status="NEW", updated_at=T1))

    _, s = sync(db_url, FakeReader([order("1", status="RESERVED", updated_at=T2)]), before=older_event)
    assert s["orders"] == [("1", "RESERVED", T2, "System 2 - RetailCo", "S2-SO-1", 2)]


def test_an_order_with_no_time_is_inserted_as_oldest_so_any_event_wins(db_url):
    _, s = sync(db_url, FakeReader([order("1", updated_at=None)]))
    assert s["orders"] == [("1", "NEW", datetime(1970, 1, 1, tzinfo=UTC), "System 2 - RetailCo", "S2-SO-1", 2)]
    # Nothing newer than the last mark was read, so there is no mark yet.
    assert s["sync_state"] == []


def test_an_order_gone_between_the_list_and_the_detail_is_skipped(db_url):
    class Vanishing(FakeReader):
        async def get_order(self, order_id):
            return None

    result, s = sync(db_url, Vanishing([order("1")]))
    assert s["orders"] == [] and s["items"] == []
    assert result.skipped == 1


@pytest.mark.parametrize(
    "reader",
    [FakeReader([order("2", updated_at=T3), order("1")], fail_on="1"), FakeReader([order("1")], fail_list=True)],
)
def test_an_error_stops_the_run_and_the_mark_does_not_move(db_url, reader):
    async def earlier_run(engine):
        async with engine.begin() as conn:
            await conn.execute(sync_state.insert().values(name=SYNC_NAME, last_updated_at=T1))

    async def work(engine):
        await earlier_run(engine)
        with pytest.raises(ReadUnavailable):
            await sync_orders(engine, reader, now=lambda: LATER)
        return await state(engine)

    s = run_with_engine(db_url, work)
    assert s["sync_state"] == [(SYNC_NAME, T1)]


def test_the_mark_never_passes_the_time_the_run_started(db_url):
    _, s = sync(db_url, FakeReader([order("1", updated_at=T3)]), now=T2)
    assert s["sync_state"] == [(SYNC_NAME, T2)]


def test_an_order_created_while_a_run_reads_is_read_by_the_next_run(db_url):
    """The run starts at T2 and lists order 1. Before its detail is read, order 1 changes at T3 and order 2 appears
    at T2 + 1 minute. The mark must stay at or before T2, so the next run still sees order 2 (D-052)."""

    class ChangingWhileRead(FakeReader):
        async def get_order(self, order_id):
            if order_id == "1" and len(self.orders) == 1:
                self.orders = [
                    order("1", status="PICKING", updated_at=T3),
                    order("2", updated_at=T2 + timedelta(minutes=1)),
                ]
            return await super().get_order(order_id)

    reader = ChangingWhileRead([order("1", updated_at=T1)])
    _, first = sync(db_url, reader, now=T2)
    assert [o[0] for o in first["orders"]] == ["1"]
    _, second = sync(db_url, reader, now=LATER)
    assert [o[0] for o in second["orders"]] == ["1", "2"]
    assert second["sync_state"] == [(SYNC_NAME, T3)]
