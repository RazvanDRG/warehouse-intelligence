"""T-010 AC-2, AC-3: the read client logs in with the service account and reads orders (fake System 1, D-047)."""

import asyncio
import base64
import json
import logging
from datetime import UTC, datetime

import httpx
import pytest

from adapters.warehouse.read_client import (
    OrderDetail,
    OrderItem,
    OrderSummary,
    Product,
    ReadClient,
    ReadUnavailable,
    ServiceSession,
)

BASE = "http://system1.example.com"
EMAIL = "wi-service@example.com"
SECRET = "not-a-real-secret-123"
T0 = 1_800_000_000.0


def jwt_with(payload: dict | None) -> str:
    """A token shaped like System 1's: three dot-separated parts; only the middle one is read (exp)."""
    if payload is None:
        return "not-a-jwt"
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"header.{body}.signature"


class Clock:
    def __init__(self, now: float = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeSystem1:
    """Answers POST /auth/login and the order and product reads; records every request."""

    def __init__(self, exp_after: float | None = 3600, orders: dict | None = None, pages: list | None = None):
        self.exp_after = exp_after
        self.clock = Clock()
        self.logins = 0
        self.requests: list[httpx.Request] = []
        self.valid: set[str] = set()
        self.orders = orders or {}
        self.pages = pages or [{"items": [], "next_cursor": None}]
        self.order_status = 200
        self.products = httpx.Response(200, json=[])

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/auth/login":
            self.logins += 1
            payload = None if self.exp_after is None else {"sub": EMAIL, "exp": int(self.clock() + self.exp_after)}
            token = jwt_with(payload) + f"#{self.logins}"
            self.valid.add(token)
            return httpx.Response(200, json={"access_token": token, "refresh_token": "r", "token_type": "bearer"})
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self.valid:
            return httpx.Response(401, json={"detail": "Invalid token"})
        if request.url.path == "/integrations/products":
            return self.products
        if request.url.path == "/integrations/orders":
            cursor = request.url.params.get("cursor")
            index = 0 if cursor is None else int(cursor)
            return httpx.Response(200, json=self.pages[index])
        if request.url.path.startswith("/integrations/orders/"):
            if self.order_status != 200:
                return httpx.Response(self.order_status, json={"detail": "x"})
            order_id = request.url.path.rsplit("/", 1)[1]
            if order_id not in self.orders:
                return httpx.Response(404, json={"detail": "Order not found"})
            return httpx.Response(200, json=self.orders[order_id])
        return httpx.Response(404)


def make(fake: FakeSystem1, email: str = EMAIL, secret: str = SECRET) -> ReadClient:
    transport = httpx.MockTransport(fake.handler)
    http = httpx.AsyncClient(base_url=BASE, timeout=1.0, transport=transport)
    session = ServiceSession(http, email, secret, clock=fake.clock)
    return ReadClient(http, session)


def run(client: ReadClient, work):
    async def go():
        try:
            return await work(client)
        finally:
            await client.aclose()

    return asyncio.run(go())


def summary(order_id=1, **kw) -> dict:
    body = {
        "id": order_id,
        "reference": f"S2-SO-{order_id}",
        "source_company": "System 2 - RetailCo",
        "status": "NEW",
        "assigned_operator_id": 2,
        "created_at": "2026-12-03T10:00:00Z",
        "updated_at": "2026-12-03T11:00:00Z",
    }
    return {**body, **kw}


def detail(order_id=1, items=None, **kw) -> dict:
    items = items if items is not None else [{"product_id": 10, "sku": "MILK-1L", "qty": 3}]
    return {**summary(order_id, **kw), "items": items, "history": []}


# AC-2: login, renew early, one re-login on 401, nothing secret in the logs


def test_logs_in_once_with_the_service_account_and_sends_the_bearer_token():
    fake = FakeSystem1(orders={"1": detail(1)})
    client = make(fake)

    async def work(c):
        await c.get_order("1")
        await c.get_order("1")

    run(client, work)
    assert fake.logins == 1
    login = fake.requests[0]
    assert login.method == "POST" and login.url.path == "/auth/login"
    assert json.loads(login.content) == {"email": EMAIL, "password": SECRET}
    reads = fake.requests[1:]
    assert all(r.headers["authorization"].startswith("Bearer header.") for r in reads)


def test_renews_the_token_60_seconds_before_it_expires():
    fake = FakeSystem1(exp_after=3600, orders={"1": detail(1)})
    client = make(fake)

    async def work(c):
        await c.get_order("1")
        fake.clock.now = T0 + 3600 - 61
        await c.get_order("1")
        assert fake.logins == 1
        fake.clock.now = T0 + 3600 - 60
        await c.get_order("1")

    run(client, work)
    assert fake.logins == 2


def test_a_token_without_a_readable_exp_is_renewed_every_10_minutes():
    fake = FakeSystem1(exp_after=None, orders={"1": detail(1)})
    client = make(fake)

    async def work(c):
        await c.get_order("1")
        fake.clock.now = T0 + 599
        await c.get_order("1")
        assert fake.logins == 1
        fake.clock.now = T0 + 600
        await c.get_order("1")

    run(client, work)
    assert fake.logins == 2


def test_a_401_logs_in_again_once_and_retries():
    fake = FakeSystem1(orders={"1": detail(1)})
    client = make(fake)

    async def work(c):
        await c.get_order("1")
        fake.valid.clear()  # System 1 revoked the token before it expired
        return await c.get_order("1")

    order = run(client, work)
    assert order.order_id == "1"
    assert fake.logins == 2


def test_a_second_401_in_a_row_is_unavailable_not_a_loop():
    fake = FakeSystem1(orders={"1": detail(1)})
    fake.order_status = 401
    client = make(fake)

    with pytest.raises(ReadUnavailable):
        run(client, lambda c: c.get_order("1"))
    assert fake.logins == 2


@pytest.mark.parametrize("status", [401, 422, 500])
def test_a_refused_login_is_unavailable(status):
    def handler(request):
        return httpx.Response(status, json={"detail": "Invalid credentials"})

    http = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    client = ReadClient(http, ServiceSession(http, EMAIL, SECRET, clock=Clock()))
    with pytest.raises(ReadUnavailable):
        run(client, lambda c: c.get_order("1"))


def test_missing_service_account_settings_refuse_before_any_call():
    fake = FakeSystem1()
    client = make(fake, email="", secret="")
    with pytest.raises(ReadUnavailable):
        run(client, lambda c: c.get_order("1"))
    assert fake.requests == []


def test_the_token_and_the_secret_never_reach_the_logs_or_errors(caplog):
    fake = FakeSystem1(orders={"1": detail(1)})
    fake.order_status = 401
    client = make(fake)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(ReadUnavailable) as refused:
        run(client, lambda c: c.get_order("1"))
    tokens = [t for t in fake.valid]
    text = caplog.text + str(refused.value)
    assert SECRET not in text
    assert all(token not in text for token in tokens)


# AC-3: the two order reads, checked against the documented fields


def test_lists_every_page_with_updated_since_and_the_cursor():
    pages = [
        {"items": [summary(3), summary(2)], "next_cursor": "1"},
        {"items": [summary(1, assigned_operator_id=None, reference=None, source_company=None)], "next_cursor": None},
    ]
    fake = FakeSystem1(pages=pages)
    client = make(fake)
    since = datetime(2026, 12, 1, tzinfo=UTC)

    async def work(c):
        return [order async for order in c.list_orders(updated_since=since)]

    orders = run(client, work)
    assert [o.order_id for o in orders] == ["3", "2", "1"]
    assert orders[0] == OrderSummary(
        order_id="3",
        status="NEW",
        reference="S2-SO-3",
        source_company="System 2 - RetailCo",
        assigned_operator_id=2,
        updated_at=datetime(2026, 12, 3, 11, tzinfo=UTC),
    )
    assert orders[2].assigned_operator_id is None
    reads = [r for r in fake.requests if r.url.path == "/integrations/orders"]
    assert reads[0].url.params["updated_since"] == since.isoformat()
    assert reads[0].url.params["limit"] == "100"
    assert "cursor" not in reads[0].url.params
    assert reads[1].url.params["cursor"] == "1"


def test_without_updated_since_the_list_reads_everything():
    fake = FakeSystem1()
    client = make(fake)

    async def work(c):
        return [order async for order in c.list_orders()]

    assert run(client, work) == []
    read = [r for r in fake.requests if r.url.path == "/integrations/orders"][0]
    assert "updated_since" not in read.url.params


def test_reads_one_order_with_its_items():
    fake = FakeSystem1(orders={"7": detail(7, items=[{"product_id": 10, "sku": None, "qty": 3}])})
    order = run(make(fake), lambda c: c.get_order("7"))
    assert order == OrderDetail(
        order_id="7",
        status="NEW",
        reference="S2-SO-7",
        source_company="System 2 - RetailCo",
        assigned_operator_id=2,
        updated_at=datetime(2026, 12, 3, 11, tzinfo=UTC),
        items=(OrderItem(product_id=10, qty=3),),
    )


def test_an_unknown_order_is_none():
    fake = FakeSystem1()
    assert run(make(fake), lambda c: c.get_order("404")) is None


@pytest.mark.parametrize(
    "broken",
    [
        {"id": "seven"},
        {"status": None},
        {"assigned_operator_id": "two"},
        {"updated_at": "yesterday"},
        {"items": [{"product_id": 10, "qty": "3"}]},
        {"items": [{"product_id": 10}]},
        {"items": "none"},
    ],
)
def test_an_answer_that_does_not_match_the_documented_fields_is_refused(broken):
    fake = FakeSystem1(orders={"7": {**detail(7), **broken}})
    with pytest.raises(ReadUnavailable):
        run(make(fake), lambda c: c.get_order("7"))


def test_a_broken_page_is_refused():
    fake = FakeSystem1(pages=[{"items": [summary(1, status=5)], "next_cursor": None}])
    client = make(fake)

    async def work(c):
        return [order async for order in c.list_orders()]

    with pytest.raises(ReadUnavailable):
        run(client, work)


@pytest.mark.parametrize("status", [403, 500, 503])
def test_other_errors_are_unavailable(status):
    fake = FakeSystem1(orders={"1": detail(1)})
    fake.order_status = status
    with pytest.raises(ReadUnavailable):
        run(make(fake), lambda c: c.get_order("1"))


def test_a_connection_error_is_unavailable():
    def handler(request):
        raise httpx.ConnectError("refused")

    http = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    client = ReadClient(http, ServiceSession(http, EMAIL, SECRET, clock=Clock()))
    with pytest.raises(ReadUnavailable):
        run(client, lambda c: c.get_order("1"))


# T-011 AC-4: the product list


def test_lists_every_product():
    fake = FakeSystem1()
    fake.products = httpx.Response(
        200,
        json=[
            {"id": 1, "sku": "SKU-010", "name": "Laptop", "stock_qty": 78},
            {"id": 2, "sku": "SKU-011", "name": "Milk", "stock_qty": 0, "added_later": "ignored"},
        ],
    )
    assert run(make(fake), lambda c: c.list_products()) == [
        Product(product_id=1, sku="SKU-010", name="Laptop", stock_qty=78),
        Product(product_id=2, sku="SKU-011", name="Milk", stock_qty=0),
    ]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, json={"items": []}),
        httpx.Response(200, json=[{"id": 1, "sku": "S", "stock_qty": 1}]),
        httpx.Response(200, json=[{"id": "1", "sku": "S", "name": "N", "stock_qty": 1}]),
        httpx.Response(200, text="not json"),
        httpx.Response(404, json={"detail": "Not Found"}),
        httpx.Response(500, json={"detail": "x"}),
    ],
)
def test_a_broken_product_list_is_refused(answer):
    fake = FakeSystem1()
    fake.products = answer
    with pytest.raises(ReadUnavailable):
        run(make(fake), lambda c: c.list_products())
