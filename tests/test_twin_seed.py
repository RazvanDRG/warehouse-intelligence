"""T-011 AC-1 to AC-5, AC-8: the seed fills the simulated layout and gives every product one bin (D-053 to D-056)."""

import asyncio
from itertools import combinations

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from adapters.warehouse.projections.tables import orders_projection, stock_projection
from adapters.warehouse.read_client import Product, ReadUnavailable
from adapters.warehouse.twin import seed as seed_module
from adapters.warehouse.twin.layout import CATEGORY_RULES, DISPATCH, LAYOUT
from adapters.warehouse.twin.mapping import category_for
from adapters.warehouse.twin.seed import SeedRefused, seed_twin
from adapters.warehouse.twin.tables import bins, category_rules, order_items_projection, product_slots, racks, zones
from core.config import Settings
from tests.dbsupport import upgraded_and_emptied
from tests.test_map import client

SEEDED = (product_slots, bins, racks, zones, category_rules)
EVERYTHING = (*SEEDED, order_items_projection, orders_projection, stock_projection)

MILK = Product(product_id=1, sku="SKU-1", name="Whole Milk 1L", stock_qty=5)
WATER = Product(product_id=2, sku="SKU-2", name="Mineral water", stock_qty=5)
MACBOOK = Product(product_id=3, sku="SKU-MAC-05", name="Laptop Apple Macbook", stock_qty=5)
APPLES = Product(product_id=4, sku="SKU-4", name="Red apples", stock_qty=5)
SOAP = Product(product_id=5, sku="SKU-5", name="Hand soap", stock_qty=5)
OTHER = Product(product_id=6, sku="SKU-test", name="Test Product", stock_qty=5)
PRODUCTS = [MILK, WATER, MACBOOK, APPLES, SOAP, OTHER]


class FakeReader:
    def __init__(self, products=(), error: Exception | None = None):
        self.products = list(products)
        self.error = error

    async def list_products(self) -> list[Product]:
        if self.error:
            raise self.error
        return self.products


@pytest.fixture
def url():
    return upgraded_and_emptied(EVERYTHING)


def with_engine(url: str, work):
    async def go():
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            return await work(engine)
        finally:
            await engine.dispose()

    return asyncio.run(go())


def seed(url: str, products=PRODUCTS, error: Exception | None = None):
    return with_engine(url, lambda engine: seed_twin(engine, FakeReader(products, error)))


def execute(url: str, *statements) -> None:
    async def work(engine):
        async with engine.begin() as conn:
            for statement in statements:
                await conn.execute(statement)

    with_engine(url, work)


def rows(url: str, query) -> list[tuple]:
    async def work(engine):
        async with engine.connect() as conn:
            return [tuple(row) for row in await conn.execute(query)]

    return with_engine(url, work)


def snapshot(url: str) -> dict:
    return {table.name: sorted(rows(url, select(table))) for table in SEEDED}


def places(url: str) -> dict[int, str]:
    """product_id -> category of the zone its bin is in."""
    query = (
        select(product_slots.c.product_id, zones.c.category)
        .join(bins, bins.c.id == product_slots.c.bin_id)
        .join(racks, racks.c.id == bins.c.rack_id)
        .join(zones, zones.c.id == racks.c.zone_id)
    )
    return dict(rows(url, query))


# AC-1: the layout itself, no database


def inside(inner, outer) -> bool:
    return (
        inner.x >= outer.x
        and inner.y >= outer.y
        and inner.x + inner.w <= outer.x + outer.w
        and inner.y + inner.h <= outer.y + outer.h
    )


def apart(a, b) -> bool:
    return a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y


def test_the_six_zones():
    assert [zone.name for zone in LAYOUT] == [
        "Fresh",
        "Dairy chilled",
        "Ambient",
        "Household",
        "Beverages heavy",
        "Dispatch",
    ]


def test_everything_sits_inside_its_parent_and_nothing_overlaps():
    assert all(apart(a, b) for a, b in combinations([zone.box for zone in LAYOUT], 2))
    for zone in LAYOUT:
        assert all(inside(rack.box, zone.box) for rack in zone.racks)
        assert all(apart(a.box, b.box) for a, b in combinations(zone.racks, 2))
        for rack in zone.racks:
            assert rack.bins
            assert all(inside(item.box, rack.box) for item in rack.bins)
            assert all(apart(a.box, b.box) for a, b in combinations(rack.bins, 2))


def test_only_dispatch_has_no_racks():
    assert [zone.category for zone in LAYOUT if not zone.racks] == [DISPATCH]


# AC-2, AC-8: the default rules


@pytest.mark.parametrize(
    ("name", "category"),
    [
        ("Laptop Apple Macbook", "ambient"),
        ("Laptop ASUS ROG 105", "ambient"),
        ("Red apples", "fresh"),
        ("Greek Yogurt", "dairy_chilled"),
        ("Orange juice 1L", "beverages_heavy"),
        ("Toilet paper", "household"),
        ("Test Product", "ambient"),
        # "cola" is inside "chocolate" and "water" inside "watermelon": the longer keyword wins.
        ("Dark chocolate", "ambient"),
        ("Watermelon", "fresh"),
    ],
)
def test_default_rules(name, category):
    assert category_for("SKU-1", name, CATEGORY_RULES) == category


def test_every_rule_names_a_zone_with_bins():
    assert {rule.category for rule in CATEGORY_RULES} <= {zone.category for zone in LAYOUT if zone.racks}


# AC-1, AC-2 on the database


def test_seed_writes_the_layout_and_places_every_product(url):
    result = seed(url)

    assert (result.placed, result.kept) == (6, 0)
    written = rows(url, select(zones.c.name, zones.c.x, zones.c.y, zones.c.w, zones.c.h).order_by(zones.c.id))
    assert written == [(z.name, z.box.x, z.box.y, z.box.w, z.box.h) for z in LAYOUT]
    all_racks = [rack for zone in LAYOUT for rack in zone.racks]
    assert rows(url, select(func.count()).select_from(racks)) == [(len(all_racks),)]
    assert rows(url, select(func.count()).select_from(bins)) == [(sum(len(rack.bins) for rack in all_racks),)]
    assert places(url) == {
        1: "dairy_chilled",
        2: "beverages_heavy",
        3: "ambient",
        4: "fresh",
        5: "household",
        6: "ambient",
    }


def test_products_fill_the_emptiest_bin_lowest_first(url):
    ambient_bins = next(sum(len(rack.bins) for rack in zone.racks) for zone in LAYOUT if zone.category == "ambient")
    products = [Product(product_id=i, sku=f"SKU-{i}", name="Rice", stock_qty=1) for i in range(1, ambient_bins + 2)]
    # The answer's sequence does not matter: products are placed by id.
    seed(url, list(reversed(products)))

    slots = [
        bin_id
        for _, bin_id in rows(url, select(product_slots.c.product_id, product_slots.c.bin_id).order_by("product_id"))
    ]
    assert slots[:ambient_bins] == sorted(set(slots)), "one product per bin, lowest bin first"
    assert slots[ambient_bins] == slots[0], "then the lowest bin again"


# AC-3


def test_a_second_run_changes_nothing(url):
    seed(url)
    before = snapshot(url)
    result = seed(url)
    assert snapshot(url) == before
    assert (result.placed, result.kept) == (0, 6)


def test_a_second_run_keeps_places_rules_and_thresholds_and_adds_new_products(url):
    seed(url, [MILK, WATER])
    execute(
        url,
        update(product_slots).where(product_slots.c.product_id == 1).values(low_stock_threshold=7),
        update(category_rules).where(category_rules.c.keyword.in_(["milk", "soap"])).values(category="fresh"),
    )
    before = snapshot(url)

    result = seed(url, [MILK, WATER, SOAP])

    after = snapshot(url)
    assert (result.placed, result.kept) == (1, 2)
    assert set(before["product_slots"]) < set(after["product_slots"]), "placed products and thresholds stay"
    for table in ("zones", "racks", "bins", "category_rules"):
        assert after[table] == before[table]
    # Milk stays where it was; soap is new, so it follows the edited rule.
    assert places(url) == {1: "dairy_chilled", 2: "beverages_heavy", 5: "fresh"}


def test_a_second_run_puts_back_a_missing_bin(url):
    seed(url, [])
    count = select(func.count()).select_from(bins)
    before = rows(url, count)
    last = select(func.max(bins.c.id)).scalar_subquery()
    execute(url, bins.delete().where(bins.c.id == last))
    assert rows(url, count) != before
    seed(url, [])
    assert rows(url, count) == before


# AC-4


def test_system_1_unavailable_writes_nothing(url):
    with pytest.raises(ReadUnavailable):
        seed(url, error=ReadUnavailable("down"))
    assert all(found == [] for found in snapshot(url).values())


def test_a_rule_naming_a_zone_without_bins_is_refused_and_writes_nothing(url):
    seed(url, [MILK])
    execute(url, update(category_rules).where(category_rules.c.keyword == "soap").values(category=DISPATCH))
    before = snapshot(url)
    with pytest.raises(SeedRefused, match="dispatch"):
        seed(url, [MILK, WATER, SOAP])
    assert snapshot(url) == before, "water, placed before the error, must not stay either"


def test_a_zone_with_an_edited_category_is_refused_with_a_clear_message(url):
    seed(url, [MILK])
    execute(url, update(zones).where(zones.c.name == "Fresh").values(category="fruit"))
    before = snapshot(url)
    with pytest.raises(SeedRefused, match="'Fresh' has category 'fruit', expected 'fresh'"):
        seed(url, [MILK, SOAP])
    assert snapshot(url) == before


def test_a_renamed_zone_keeps_its_name(url):
    seed(url, [])
    execute(url, update(zones).where(zones.c.category == "fresh").values(name="Fruit and veg"))
    before = snapshot(url)
    seed(url, [])
    assert snapshot(url) == before


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (ReadUnavailable("login answered 500"), "login answered 500"),
        (SeedRefused("no bins"), "no bins"),
        (OperationalError("SELECT 1", {}, Exception("db.internal.example.com")), "OperationalError"),
        (ConnectionRefusedError("db.internal.example.com"), "ConnectionRefusedError"),
    ],
)
def test_the_command_ends_with_a_short_message_and_exit_code_1(monkeypatch, capsys, error, shown):
    async def fail(engine, reader):
        raise error

    monkeypatch.setattr(seed_module, "Settings", lambda: Settings(_env_file=None))
    monkeypatch.setattr(seed_module, "seed_twin", fail)
    assert asyncio.run(seed_module.main()) == 1
    message = capsys.readouterr().err
    assert "nothing written" in message and shown in message
    assert "db.internal" not in message


# AC-5


def test_the_map_shows_the_seeded_zones_and_products(url):
    seed(url)
    found = client(url).get("/map").json()["zones"]
    assert {zone["name"]: zone["product_count"] for zone in found} == {
        "Fresh": 1,
        "Dairy chilled": 1,
        "Ambient": 2,
        "Household": 1,
        "Beverages heavy": 1,
        "Dispatch": 0,
    }
    dairy = next(zone["id"] for zone in found if zone["name"] == "Dairy chilled")
    detail = client(url).get(f"/map/zones/{dairy}").json()
    products = [
        product["product_id"] for rack in detail["racks"] for item in rack["bins"] for product in item["products"]
    ]
    assert products == [1]
