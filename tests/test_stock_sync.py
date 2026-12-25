"""T-012 AC-1: the stock sync fills stock_projection from System 1's product list (D-057)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from adapters.warehouse import stock_sync
from adapters.warehouse.projections.tables import stock_projection
from adapters.warehouse.read_client import Product, ReadUnavailable
from adapters.warehouse.stock_sync import sync_stock
from tests.dbsupport import upgraded_and_emptied
from tests.test_projections import run_with_engine

T1 = datetime(2026, 12, 26, 10, tzinfo=UTC)
T2 = datetime(2026, 12, 26, 11, tzinfo=UTC)
T3 = datetime(2026, 12, 26, 12, tzinfo=UTC)

MILK = Product(product_id=10, sku="MILK-1L", name="Milk 1L", stock_qty=40)
RICE = Product(product_id=11, sku="RICE-1KG", name="Rice 1kg", stock_qty=0)


class FakeReader:
    """Stands in for ReadClient; on_read runs while the products are being read."""

    def __init__(self, products=(), fail: bool = False, on_read=None):
        self.products = list(products)
        self.fail = fail
        self.on_read = on_read

    async def list_products(self):
        if self.on_read:
            self.on_read()
        if self.fail:
            raise ReadUnavailable("System 1 down")
        return self.products


@pytest.fixture
def db_url():
    return upgraded_and_emptied((stock_projection,))


def row(product_id=10, sku="OLD", name="Old name", stock_qty=5, updated_at=T1) -> dict:
    return {"product_id": product_id, "sku": sku, "name": name, "stock_qty": stock_qty, "updated_at": updated_at}


async def rows(engine) -> list[tuple]:
    async with engine.connect() as conn:
        return [tuple(r) for r in await conn.execute(select(stock_projection).order_by(stock_projection.c.product_id))]


def sync(url, reader, before=(), now=lambda: T2):
    async def work(engine):
        if before:
            async with engine.begin() as conn:
                await conn.execute(stock_projection.insert(), list(before))
        result = await sync_stock(engine, reader, now=now)
        return result, await rows(engine)

    return run_with_engine(url, work)


def test_fills_every_product_with_the_time_the_read_started(db_url):
    clock = {"now": T2}
    reader = FakeReader([MILK, RICE], on_read=lambda: clock.update(now=T3))
    result, found = sync(db_url, reader, now=lambda: clock["now"])
    assert found == [(10, "MILK-1L", "Milk 1L", 40, T2), (11, "RICE-1KG", "Rice 1kg", 0, T2)]
    assert (result.products, result.written) == (2, 2)


def test_an_older_row_is_replaced(db_url):
    result, found = sync(db_url, FakeReader([MILK]), before=[row(updated_at=T1)])
    assert found == [(10, "MILK-1L", "Milk 1L", 40, T2)]
    assert result.written == 1


def test_a_newer_number_from_an_event_is_kept(db_url):
    result, found = sync(db_url, FakeReader([MILK, RICE]), before=[row(stock_qty=39, updated_at=T3)])
    assert found == [(10, "OLD", "Old name", 39, T3), (11, "RICE-1KG", "Rice 1kg", 0, T2)]
    assert (result.products, result.written) == (2, 1)


def test_a_second_run_replaces_the_numbers_of_the_first(db_url):
    sync(db_url, FakeReader([MILK]), now=lambda: T1)
    sold = Product(product_id=10, sku="MILK-1L", name="Milk 1L", stock_qty=3)
    _, found = sync(db_url, FakeReader([sold]), now=lambda: T2)
    assert found == [(10, "MILK-1L", "Milk 1L", 3, T2)]


def test_a_product_missing_from_system_1_keeps_its_row(db_url):
    _, found = sync(db_url, FakeReader([RICE]), before=[row()])
    assert found == [(10, "OLD", "Old name", 5, T1), (11, "RICE-1KG", "Rice 1kg", 0, T2)]


def test_a_failed_read_writes_nothing(db_url):
    async def work(engine):
        async with engine.begin() as conn:
            await conn.execute(stock_projection.insert(), [row()])
        with pytest.raises(ReadUnavailable):
            await sync_stock(engine, FakeReader(fail=True), now=lambda: T2)
        return await rows(engine)

    assert run_with_engine(db_url, work) == [(10, "OLD", "Old name", 5, T1)]


def test_no_products_writes_nothing(db_url):
    result, found = sync(db_url, FakeReader([]))
    assert found == []
    assert (result.products, result.written) == (0, 0)


def test_more_products_than_one_batch(db_url, monkeypatch):
    monkeypatch.setattr(stock_sync, "BATCH_SIZE", 2)
    products = [Product(product_id=i, sku=f"SKU-{i}", name=f"Item {i}", stock_qty=i) for i in range(1, 6)]
    result, found = sync(db_url, FakeReader(products))
    assert [(r[0], r[3]) for r in found] == [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)]
    assert result.written == 5
