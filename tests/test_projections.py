"""T-005: System 1 events fill orders_projection, order_events_log and stock_projection (D-023 to D-028)."""

import asyncio
import random
import uuid
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from adapters.warehouse.events import parse_message
from adapters.warehouse.kafka_source import KafkaEventSource
from adapters.warehouse.projections.handlers import PayloadError, UnknownEventType, normalize_status, project
from adapters.warehouse.projections.tables import order_events_log, orders_projection, stock_projection
from core.db.tables import dead_letters, processed_events
from core.deadletter import PermanentError, PostgresDeadLetterSink
from core.events import Position
from core.idempotency import idempotent
from tests.dbsupport import upgraded_and_emptied
from tests.test_deadletter import FakeSleep
from tests.test_events import FakeConsumer, FakeMessage, encode

ORDER = 42
T1 = "2026-11-21T10:00:00+00:00"
T2 = "2026-11-21T10:05:00+00:00"
T3 = "2026-11-21T10:10:00+00:00"

ALL_TABLES = (order_events_log, orders_projection, stock_projection, processed_events, dead_letters)


def event_id(n: int) -> str:
    return str(uuid.UUID(int=n))


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def body(n, event_type, payload, occurred_at=T1, order_id=ORDER, request_id="req-test-1") -> dict:
    return {
        "event_id": event_id(n),
        "event_type": event_type,
        "occurred_at": occurred_at,
        "order_id": order_id,
        "request_id": request_id,
        "payload": payload,
    }


def audit(n, to_status, from_status=None, occurred_at=T1, action="STATUS_CHANGE", actor_role="operator", **kw):
    payload = {"action": action, "from_status": from_status, "to_status": to_status, "actor_role": actor_role}
    return body(n, "wms.order.audit", payload, occurred_at, **kw)


def stock(n, event_type, products, occurred_at=T1, **kw):
    return body(n, event_type, {"order_id": ORDER, "products": products}, occurred_at, **kw)


def product(product_id=1, stock_qty=78, sku="SKU-010", name="Test Laptop 105"):
    return {"product_id": product_id, "sku": sku, "name": name, "stock_qty": stock_qty}


def pick(n, items, occurred_at=T1, **kw):
    return body(n, "wms.pick.completed", {"order_id": ORDER, "items": items}, occurred_at, **kw)


def as_event(raw: dict, offset: int = 0):
    return replace(parse_message(encode(raw)), position=Position(raw["event_type"], 0, offset))


class RecordingWriter:
    """Stands in for the writer: records statements, touches no database."""

    def __init__(self):
        self.statements = []

    async def execute(self, statement, parameters=None):
        self.statements.append(statement)


# D-023: status text


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ("OrderStatus.NEW", "NEW"),
        ("OrderStatus.SHIPPED", "SHIPPED"),
        ("RESERVED", "RESERVED"),
        ("Status.NEW", "Status.NEW"),
        ("OrderStatus.", "OrderStatus."),
        (None, None),
    ],
)
def test_normalize_status(sent, stored):
    assert normalize_status(sent) == stored


# AC-8, D-027, D-028: bad payloads and unknown types are refused before any write


@pytest.mark.parametrize(
    "raw",
    [
        stock(1, "wms.stock.reserved", None) | {"payload": {"order_id": ORDER}},
        stock(1, "wms.stock.released", [{"product_id": 1, "sku": "SKU-010", "name": "x"}]),
        stock(1, "wms.stock.reserved", [product(product_id="1")]),
        stock(1, "wms.stock.reserved", [product(stock_qty=7.5)]),
        stock(1, "wms.stock.reserved", "not a list"),
        pick(1, None) | {"payload": {"order_id": ORDER}},
        pick(1, [{"product_id": 1}]),
        audit(1, "OrderStatus.NEW") | {"payload": {"action": "CREATED", "from_status": None, "actor_role": None}},
        audit(1, "OrderStatus.NEW", action=None),
        audit(1, 5),
    ],
    ids=[
        "stock-no-products",
        "stock-line-no-qty",
        "stock-product-id-text",
        "stock-qty-not-whole",
        "stock-products-not-list",
        "pick-no-items",
        "pick-item-no-qty",
        "audit-no-to-status",
        "audit-no-action",
        "audit-status-not-text",
    ],
)
def test_broken_payload_is_a_payload_error_and_writes_nothing(raw):
    writer = RecordingWriter()
    with pytest.raises(PayloadError, match=raw["event_type"]):
        asyncio.run(project(as_event(raw), writer))
    assert writer.statements == []


def test_unknown_event_type_is_refused_and_writes_nothing():
    writer = RecordingWriter()
    raw = body(1, "wms.order.archived", {"order_id": ORDER})
    with pytest.raises(UnknownEventType, match="wms.order.archived"):
        asyncio.run(project(replace(parse_message(encode(raw)), position=Position("wms.order.audit", 0, 0)), writer))
    assert writer.statements == []


def test_refusals_skip_the_retries():
    assert issubclass(PayloadError, PermanentError)
    assert issubclass(UnknownEventType, PermanentError)


# On the local test database


@pytest.fixture
def db_url():
    return upgraded_and_emptied(ALL_TABLES)


def run_with_engine(url, work):
    async def main():
        engine = create_async_engine(url)
        try:
            return await work(engine)
        finally:
            await engine.dispose()

    return asyncio.run(main())


def handle(url, *raws):
    """Each raw envelope through the duplicate check and the projection, at offsets 0, 1, 2..."""

    async def work(engine):
        handler = idempotent(engine, project)
        for offset, raw in enumerate(raws):
            await handler(as_event(raw, offset))
        return await tables(engine)

    return run_with_engine(url, work)


async def tables(engine) -> dict:
    async with engine.connect() as conn:
        # The columns events write; the order sync fills the rest (T-010, D-046).
        orders = (
            await conn.execute(
                select(
                    orders_projection.c.order_id, orders_projection.c.status, orders_projection.c.updated_at
                ).order_by(orders_projection.c.order_id)
            )
        ).all()
        details = (
            await conn.execute(
                select(
                    orders_projection.c.source_company,
                    orders_projection.c.reference,
                    orders_projection.c.assigned_operator_id,
                )
            )
        ).all()
        history = (
            await conn.execute(
                select(
                    order_events_log.c.event_id,
                    order_events_log.c.order_id,
                    order_events_log.c.action,
                    order_events_log.c.from_status,
                    order_events_log.c.to_status,
                    order_events_log.c.actor_role,
                    order_events_log.c.request_id,
                    order_events_log.c.occurred_at,
                ).order_by(order_events_log.c.occurred_at, order_events_log.c.event_id)
            )
        ).all()
        products = (await conn.execute(select(stock_projection).order_by(stock_projection.c.product_id))).all()
        processed = (await conn.execute(select(processed_events.c.event_id))).scalars().all()
        letters = (await conn.execute(select(dead_letters.c.offset, dead_letters.c.error))).all()
    return {
        "orders": [tuple(r) for r in orders],
        "details": [tuple(r) for r in details],
        "history": [tuple(r) for r in history],
        "stock": [tuple(r) for r in products],
        "processed": sorted(processed),
        "dead_letters": [tuple(r) for r in letters],
    }


# AC-2: audit events set the order status and add history


def test_audit_events_set_status_and_history(db_url):
    state = handle(
        db_url,
        audit(1, "OrderStatus.NEW", action="CREATED", actor_role=None, occurred_at=T1, request_id=None),
        audit(2, "OrderStatus.RESERVED", "OrderStatus.NEW", occurred_at=T2),
    )
    assert state["orders"] == [(str(ORDER), "RESERVED", at(T2))]
    # Events carry no order details; the order sync fills them (T-010, D-025).
    assert state["details"] == [(None, None, None)]
    assert state["history"] == [
        (event_id(1), str(ORDER), "CREATED", None, "NEW", None, None, at(T1)),
        (event_id(2), str(ORDER), "STATUS_CHANGE", "NEW", "RESERVED", "operator", "req-test-1", at(T2)),
    ]
    assert state["processed"] == [event_id(1), event_id(2)]


def test_audit_without_to_status_adds_history_only(db_url):
    state = handle(
        db_url,
        audit(1, "OrderStatus.NEW", occurred_at=T1),
        audit(2, None, "OrderStatus.NEW", action="NOTE", occurred_at=T2),
    )
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]
    assert [h[2:5] for h in state["history"]] == [("STATUS_CHANGE", None, "NEW"), ("NOTE", "NEW", None)]


def test_orders_are_kept_apart(db_url):
    state = handle(
        db_url,
        audit(1, "OrderStatus.NEW", order_id=7),
        audit(2, "OrderStatus.RESERVED", "OrderStatus.NEW", order_id=8, occurred_at=T2),
    )
    assert state["orders"] == [("7", "NEW", at(T1)), ("8", "RESERVED", at(T2))]


# AC-3: stock events set the product rows and add history


def test_stock_events_set_products_and_history(db_url):
    state = handle(
        db_url,
        stock(1, "wms.stock.reserved", [product(1, 78), product(2, 5, "SKU-020", "Test Mouse")], occurred_at=T1),
        stock(2, "wms.stock.released", [product(1, 80)], occurred_at=T2),
    )
    assert state["stock"] == [
        (1, "SKU-010", "Test Laptop 105", 80, at(T2)),
        (2, "SKU-020", "Test Mouse", 5, at(T1)),
    ]
    assert state["history"] == [
        (event_id(1), str(ORDER), "wms.stock.reserved", None, None, None, "req-test-1", at(T1)),
        (event_id(2), str(ORDER), "wms.stock.released", None, None, None, "req-test-1", at(T2)),
    ]
    # Stock events create no order row: only audit events carry a status.
    assert state["orders"] == []


def test_stock_event_updates_sku_and_name(db_url):
    state = handle(
        db_url,
        stock(1, "wms.stock.reserved", [product(1, 78)], occurred_at=T1),
        stock(2, "wms.stock.reserved", [product(1, 77, "SKU-011", "Renamed Laptop")], occurred_at=T2),
    )
    assert state["stock"] == [(1, "SKU-011", "Renamed Laptop", 77, at(T2))]


# AC-4: pick.completed adds history and changes nothing else


def test_pick_completed_adds_history_only(db_url):
    state = handle(
        db_url,
        audit(1, "OrderStatus.PICKING", "OrderStatus.RESERVED", occurred_at=T1),
        stock(2, "wms.stock.reserved", [product(1, 78)], occurred_at=T1),
        pick(3, [{"product_id": 1, "qty": 3}], occurred_at=T2),
    )
    assert state["orders"] == [(str(ORDER), "PICKING", at(T1))]
    assert state["stock"] == [(1, "SKU-010", "Test Laptop 105", 78, at(T1))]
    assert state["history"][-1] == (
        event_id(3),
        str(ORDER),
        "wms.pick.completed",
        None,
        None,
        None,
        "req-test-1",
        at(T2),
    )


# AC-5, D-024: an older event never overwrites a newer one


def test_older_audit_does_not_overwrite_status(db_url):
    state = handle(
        db_url,
        audit(3, "OrderStatus.SHIPPED", "OrderStatus.PICKED", occurred_at=T3),
        audit(2, "OrderStatus.PICKED", "OrderStatus.PICKING", occurred_at=T2),
    )
    assert state["orders"] == [(str(ORDER), "SHIPPED", at(T3))]
    assert [h[0] for h in state["history"]] == [event_id(2), event_id(3)]


def test_older_stock_event_does_not_overwrite_stock(db_url):
    state = handle(
        db_url,
        stock(3, "wms.stock.reserved", [product(1, 70), product(2, 9, "SKU-020", "Test Mouse")], occurred_at=T3),
        stock(2, "wms.stock.released", [product(1, 78), product(3, 4, "SKU-030", "Test Cable")], occurred_at=T2),
    )
    # Product 1 keeps the newer value; product 3 is new, so the older event still creates it.
    assert state["stock"] == [
        (1, "SKU-010", "Test Laptop 105", 70, at(T3)),
        (2, "SKU-020", "Test Mouse", 9, at(T3)),
        (3, "SKU-030", "Test Cable", 4, at(T2)),
    ]
    assert len(state["history"]) == 2


# T-006 AC-5, D-024: the order events arrive in does not change the current rows


def test_order_of_arrival_does_not_change_current_rows():
    events = [
        audit(1, "OrderStatus.NEW", occurred_at=T1),
        stock(2, "wms.stock.reserved", [product(1, 70), product(2, 9, "SKU-020", "Test Mouse")], occurred_at=T1),
        audit(3, "OrderStatus.PICKED", "OrderStatus.NEW", occurred_at=T2),
        stock(4, "wms.stock.released", [product(1, 78)], occurred_at=T2),
        pick(5, [{"product_id": 1, "qty": 8}], occurred_at=T2),
        audit(6, "OrderStatus.SHIPPED", "OrderStatus.PICKED", occurred_at=T3),
    ]
    shuffled = events[:]
    random.Random(6).shuffle(shuffled)
    states = []
    for order in (events, list(reversed(events)), shuffled):
        state = handle(upgraded_and_emptied(ALL_TABLES), *order)
        states.append({key: state[key] for key in ("orders", "stock", "history", "processed")})
    assert states[0] == states[1] == states[2]
    assert states[0]["orders"] == [(str(ORDER), "SHIPPED", at(T3))]
    assert states[0]["stock"] == [
        (1, "SKU-010", "Test Laptop 105", 78, at(T2)),
        (2, "SKU-020", "Test Mouse", 9, at(T1)),
    ]


# AC-6: the same event twice writes once


def test_same_event_twice_writes_once(db_url):
    first = audit(1, "OrderStatus.NEW", occurred_at=T1)
    again = stock(2, "wms.stock.reserved", [product(1, 78)], occurred_at=T2)
    state = handle(db_url, first, again, first, again)
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]
    assert state["stock"] == [(1, "SKU-010", "Test Laptop 105", 78, at(T2))]
    assert [h[0] for h in state["history"]] == [event_id(1), event_id(2)]
    assert state["processed"] == [event_id(1), event_id(2)]


# AC-8: through the reader, refused events go to dead_letters at once and nothing is projected


def test_broken_payload_and_unknown_type_are_dead_lettered_at_once(db_url):
    broken = stock(1, "wms.stock.reserved", None) | {"payload": {"order_id": ORDER}}
    unknown = body(2, "wms.order.archived", {"order_id": ORDER})
    good = audit(3, "OrderStatus.NEW")
    consumer = FakeConsumer(
        [
            FakeMessage(encode(broken), topic="wms.stock.reserved", offset=0),
            FakeMessage(encode(unknown), topic="wms.order.audit", offset=0),
            FakeMessage(encode(good), topic="wms.order.audit", offset=1),
        ]
    )
    sleep = FakeSleep()

    async def work(engine):
        source = KafkaEventSource(consumer, dead_letters=PostgresDeadLetterSink(engine), sleep=sleep)
        await source.consume(idempotent(engine, project))
        return await tables(engine)

    state = run_with_engine(db_url, work)
    assert sleep.waits == []
    assert len(state["dead_letters"]) == 2
    errors = " | ".join(error for _, error in state["dead_letters"])
    assert "PayloadError" in errors and "products" in errors
    assert "UnknownEventType" in errors and "wms.order.archived" in errors
    assert state["stock"] == []
    assert [h[0] for h in state["history"]] == [event_id(3)]
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]
    assert state["processed"] == [event_id(3)]
    assert consumer.commits == [
        {("wms.stock.reserved", 0): 1},
        {("wms.order.audit", 0): 1},
        {("wms.order.audit", 0): 2},
    ]
