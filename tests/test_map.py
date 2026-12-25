"""T-010 AC-5, AC-6: the /map endpoints, and an operator sees only their own orders (D-049, D-051)."""

import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from adapters.warehouse.projections.tables import orders_projection, stock_projection
from adapters.warehouse.twin.map_queries import MapSettings
from adapters.warehouse.twin.tables import bins, order_items_projection, product_slots, racks, zones
from api.main import create_app
from api.routers.map import get_engine, get_map_settings
from core.config import Settings
from core.security.identity import Identity
from tests.dbsupport import upgraded_and_emptied
from tests.identitysupport import ADMIN, OPERATOR, FakeIdentitySource, use_fake_identity

T1 = datetime(2026, 12, 3, 10, tzinfo=UTC)
OTHER_TOKEN = "other-operator-token"
OTHER = {"Authorization": f"Bearer {OTHER_TOKEN}"}
# The operator in tests.identitysupport is System 1 user 2; the other operator is user 3.
ME, THEM = 2, 3
TABLES = (product_slots, bins, racks, zones, order_items_projection, orders_projection, stock_projection)


def box(x=0, y=0, w=10, h=10) -> dict:
    return {"x": x, "y": y, "w": w, "h": h}


async def seed(url: str) -> dict:
    """Two zones; products 10 and 12 in Dairy, 11 in Ambient, 99 has no slot. Five orders."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:

            async def add(table, **values) -> int:
                return (await conn.execute(table.insert().values(**values).returning(table.c.id))).scalar_one()

            dairy = await add(zones, name="Dairy chilled", category="dairy", **box(0, 0, 100, 50))
            ambient = await add(zones, name="Ambient", category="ambient", **box(0, 60, 100, 50))
            rack_d = await add(racks, zone_id=dairy, name="D1", **box(5, 5, 20, 40))
            rack_a = await add(racks, zone_id=ambient, name="A1", **box(5, 65, 20, 40))
            bin_d = await add(bins, rack_id=rack_d, name="D1-1", capacity=50, **box(6, 6, 8, 8))
            bin_a = await add(bins, rack_id=rack_a, name="A1-1", capacity=80, **box(6, 66, 8, 8))
            await conn.execute(
                product_slots.insert(),
                [
                    {"product_id": 10, "bin_id": bin_d, "low_stock_threshold": None},
                    {"product_id": 12, "bin_id": bin_d, "low_stock_threshold": 5},
                    {"product_id": 11, "bin_id": bin_a, "low_stock_threshold": None},
                ],
            )
            await conn.execute(
                stock_projection.insert(),
                [
                    {"product_id": 10, "sku": "MILK-1L", "name": "Milk 1L", "stock_qty": 40, "updated_at": T1},
                    {"product_id": 11, "sku": "RICE-1KG", "name": "Rice 1kg", "stock_qty": 7, "updated_at": T1},
                ],
            )
            orders = [
                ("1", "NEW", ME, [(10, 2)]),
                ("2", "RESERVED", THEM, [(11, 1)]),
                ("3", "SHIPPED", ME, [(11, 4)]),
                ("4", "PICKING", ME, [(10, 1), (12, 3)]),
                ("5", "NEW", None, [(99, 1)]),
            ]
            for order_id, status, operator, items in orders:
                await conn.execute(
                    orders_projection.insert().values(
                        order_id=order_id,
                        status=status,
                        updated_at=T1,
                        reference=f"S2-SO-{order_id}",
                        source_company="System 2 - RetailCo",
                        assigned_operator_id=operator,
                    )
                )
                await conn.execute(
                    order_items_projection.insert(),
                    [{"order_id": order_id, "product_id": p, "qty": q} for p, q in items],
                )
        return {"dairy": dairy, "ambient": ambient, "rack_d": rack_d, "bin_d": bin_d}
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def world():
    url = upgraded_and_emptied(TABLES)
    ids = asyncio.run(seed(url))
    return url, ids


def client(url: str | None = None, headers=ADMIN, down: bool = False, **settings) -> TestClient:
    app = create_app(Settings(_env_file=None))
    app.dependency_overrides[get_map_settings] = lambda: MapSettings(_env_file=None, **settings)
    source = FakeIdentitySource(down=down)
    source.known[OTHER_TOKEN] = Identity(user_id=str(THEM), role="operator")
    use_fake_identity(app, source)
    if url is not None:
        # NullPool: each request runs in its own event loop, so no connection is reused across loops.
        app.dependency_overrides[get_engine] = lambda: create_async_engine(url, poolclass=NullPool)
    return TestClient(app, headers=headers)


# AC-5: access without a database


@pytest.mark.parametrize("path", ["/map", "/map/zones/1", "/map/orders/1", f"/map/route?operator_id={ME}"])
def test_no_token_is_401(path):
    assert client(headers={}).get(path).status_code == 401


@pytest.mark.parametrize("path", ["/map", "/map/zones/1", "/map/orders/1", f"/map/route?operator_id={ME}"])
def test_identity_down_is_503(path):
    assert client(down=True).get(path).status_code == 503


# AC-5: shapes, admin sees everything


def test_map_lists_zones_with_products_and_active_orders(world):
    url, ids = world
    response = client(url).get("/map")
    assert response.status_code == 200
    assert response.json() == {
        "zones": [
            {
                "id": ids["dairy"],
                "name": "Dairy chilled",
                "category": "dairy",
                **box(0, 0, 100, 50),
                "product_count": 2,
                "active_order_count": 2,  # orders 1 and 4
                "stock_health": "ok",  # product 12 has no stock number and does not count
                "has_picking": True,  # order 4
            },
            {
                "id": ids["ambient"],
                "name": "Ambient",
                "category": "ambient",
                **box(0, 60, 100, 50),
                "product_count": 1,
                "active_order_count": 1,  # order 2; order 3 is shipped
                "stock_health": "low",  # 7 units, default limit 10
                "has_picking": False,
            },
        ]
    }


def test_zone_detail_has_racks_bins_and_products(world):
    url, ids = world
    response = client(url).get(f"/map/zones/{ids['dairy']}")
    assert response.status_code == 200
    assert response.json() == {
        "id": ids["dairy"],
        "name": "Dairy chilled",
        "category": "dairy",
        **box(0, 0, 100, 50),
        "racks": [
            {
                "id": ids["rack_d"],
                "name": "D1",
                **box(5, 5, 20, 40),
                "bins": [
                    {
                        "id": ids["bin_d"],
                        "name": "D1-1",
                        **box(6, 6, 8, 8),
                        "capacity": 50,
                        "products": [
                            {
                                "product_id": 10,
                                "sku": "MILK-1L",
                                "name": "Milk 1L",
                                "stock_qty": 40,
                                "stock_health": "ok",
                            },
                            # A slot before the first stock event: no stock data yet.
                            {
                                "product_id": 12,
                                "sku": None,
                                "name": None,
                                "stock_qty": None,
                                "stock_health": "unknown",
                            },
                        ],
                    }
                ],
            }
        ],
    }


def test_unknown_zone_is_404(world):
    url, _ = world
    assert client(url).get("/map/zones/999999").status_code == 404


def test_order_shows_its_items_and_zones(world):
    url, ids = world
    response = client(url).get("/map/orders/4")
    assert response.status_code == 200
    assert response.json() == {
        "order_id": "4",
        "status": "PICKING",
        "reference": "S2-SO-4",
        "source_company": "System 2 - RetailCo",
        "assigned_operator_id": ME,
        "items": [
            {"product_id": 10, "qty": 1, "zone_id": ids["dairy"]},
            {"product_id": 12, "qty": 3, "zone_id": ids["dairy"]},
        ],
        "zone_ids": [ids["dairy"]],
    }


def test_a_product_without_a_slot_has_no_zone(world):
    url, _ = world
    body = client(url).get("/map/orders/5").json()
    assert body["items"] == [{"product_id": 99, "qty": 1, "zone_id": None}]
    assert body["zone_ids"] == []


def test_unknown_order_is_404(world):
    url, _ = world
    assert client(url).get("/map/orders/nope").status_code == 404


def test_admin_route_for_any_operator_skips_finished_orders(world):
    url, ids = world
    response = client(url).get(f"/map/route?operator_id={ME}")
    assert response.status_code == 200
    # Order 3 (Ambient) is shipped, so only Dairy is left.
    assert response.json() == {"operator_id": ME, "method": "unordered", "zone_ids": [ids["dairy"]]}
    assert client(url).get(f"/map/route?operator_id={THEM}").json()["zone_ids"] == [ids["ambient"]]


def test_route_needs_an_operator_id(world):
    url, _ = world
    assert client(url).get("/map/route").status_code == 422


# AC-6: an operator sees only their own orders


def test_operator_map_counts_only_their_orders(world):
    url, _ = world
    zones_seen = client(url, headers=OPERATOR).get("/map").json()["zones"]
    assert [(z["name"], z["product_count"], z["active_order_count"]) for z in zones_seen] == [
        ("Dairy chilled", 2, 2),
        ("Ambient", 1, 0),
    ]
    other = client(url, headers=OTHER).get("/map").json()["zones"]
    assert [z["active_order_count"] for z in other] == [0, 1]
    # Order 4 is in PICKING and belongs to the first operator only.
    assert [z["has_picking"] for z in zones_seen] == [True, False]
    assert [z["has_picking"] for z in other] == [False, False]


def test_operator_sees_their_own_order(world):
    url, _ = world
    assert client(url, headers=OPERATOR).get("/map/orders/1").status_code == 200


@pytest.mark.parametrize("order_id", ["2", "5"])
def test_another_operators_or_unassigned_order_is_404_for_an_operator(world, order_id):
    url, _ = world
    response = client(url, headers=OPERATOR).get(f"/map/orders/{order_id}")
    assert response.status_code == 404
    assert response.json() == client(url, headers=OPERATOR).get("/map/orders/nope").json()


def test_operator_gets_their_own_route_but_not_anothers(world):
    url, ids = world
    mine = client(url, headers=OPERATOR).get(f"/map/route?operator_id={ME}")
    assert mine.status_code == 200
    assert mine.json()["zone_ids"] == [ids["dairy"]]
    assert client(url, headers=OPERATOR).get(f"/map/route?operator_id={THEM}").status_code == 403


def test_operator_can_open_any_zone(world):
    url, ids = world
    assert client(url, headers=OPERATOR).get(f"/map/zones/{ids['ambient']}").status_code == 200


# T-012 AC-2, AC-3: stock health per product and per zone (D-058, D-059)


async def reseed_stock(url: str, products: list[tuple[int, int | None, int | None]]) -> None:
    """Puts these (product_id, stock_qty, own limit) in the Dairy bin; None stock means no stock row."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            bin_d = (await conn.execute(select(bins.c.id).where(bins.c.name == "D1-1"))).scalar_one()
            await conn.execute(product_slots.delete())
            await conn.execute(stock_projection.delete())
            for product_id, stock_qty, limit in products:
                await conn.execute(
                    product_slots.insert().values(product_id=product_id, bin_id=bin_d, low_stock_threshold=limit)
                )
                if stock_qty is not None:
                    await conn.execute(
                        stock_projection.insert().values(
                            product_id=product_id, sku=f"S{product_id}", name="x", stock_qty=stock_qty, updated_at=T1
                        )
                    )
    finally:
        await engine.dispose()


@pytest.fixture
def dairy_with():
    """Its own rows, so the module's shared world is rebuilt after each use."""
    url = upgraded_and_emptied(TABLES)
    ids = asyncio.run(seed(url))

    def health(products, **settings) -> tuple[str, list[str]]:
        asyncio.run(reseed_stock(url, products))
        api = client(url, **settings)
        zone = next(z for z in api.get("/map").json()["zones"] if z["id"] == ids["dairy"])
        detail = api.get(f"/map/zones/{ids['dairy']}").json()
        return zone["stock_health"], [p["stock_health"] for p in detail["racks"][0]["bins"][0]["products"]]

    return health


@pytest.mark.parametrize(
    ("products", "zone", "each"),
    [
        ([], "empty", []),
        ([(1, None, None)], "unknown", ["unknown"]),
        ([(1, 11, None)], "ok", ["ok"]),
        ([(1, 10, None)], "low", ["low"]),
        ([(1, 1, None)], "low", ["low"]),
        ([(1, 0, None)], "out", ["out"]),
        ([(1, -2, None)], "out", ["out"]),
        # Its own limit wins over the default, also when it is 0.
        ([(1, 10, 5)], "ok", ["ok"]),
        ([(1, 30, 30)], "low", ["low"]),
        ([(1, 1, 0)], "ok", ["ok"]),
        # The worst product decides; one with no number does not count.
        ([(1, 50, None), (2, 3, None)], "low", ["ok", "low"]),
        ([(1, 50, None), (2, 3, None), (3, 0, None)], "out", ["ok", "low", "out"]),
        ([(1, 50, None), (2, None, None)], "ok", ["ok", "unknown"]),
    ],
)
def test_stock_health(dairy_with, products, zone, each):
    assert dairy_with(products) == (zone, each)


def test_the_default_limit_comes_from_settings(dairy_with):
    assert dairy_with([(1, 15, None)], low_stock_threshold=20) == ("low", ["low"])


def test_the_default_limit_is_10_and_never_negative():
    assert MapSettings(_env_file=None).low_stock_threshold == 10
    with pytest.raises(ValidationError):
        MapSettings(_env_file=None, low_stock_threshold=-1)
