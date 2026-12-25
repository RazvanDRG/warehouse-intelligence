"""Reads orders and products from System 1 with WI's service account (architecture section 4, D-046, D-047, D-053).

ServiceSession logs in at POST /auth/login and keeps only the access token. It renews the token 60 s before the
exp inside it (read without checking the signature: WI only needs the time), every 10 minutes when exp cannot be
read, and once more after a 401. ReadClient reads GET /integrations/orders (cursor pages, newest first),
GET /integrations/orders/{id} and GET /integrations/products, and checks each answer against the documented fields:
anything else raises ReadUnavailable, so the caller writes nothing. The token and the login secret are never logged
or put in an error.
"""

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime

import httpx
from pydantic import BaseModel, ConfigDict, RootModel, StrictInt, StrictStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

RENEW_BEFORE_SECONDS = 60
# When exp cannot be read; System 1 tokens last 60 minutes by default.
FALLBACK_LIFETIME_SECONDS = 600
PAGE_SIZE = 100


class ReadSettings(BaseSettings):
    """WI_SERVICE_URL, WI_SERVICE_EMAIL, WI_SERVICE_PASSWORD; unset URL means a local System 1."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="WI_SERVICE_", extra="ignore")

    url: str = "http://localhost:8000"
    email: str = ""
    password: str = ""
    timeout_seconds: float = 5.0


class ReadUnavailable(Exception):
    """System 1 could not be read or answered something WI does not understand; nothing should be written."""


@dataclass(frozen=True)
class OrderSummary:
    order_id: str
    status: str
    reference: str | None
    source_company: str | None
    assigned_operator_id: int | None
    updated_at: datetime | None


@dataclass(frozen=True)
class OrderItem:
    product_id: int
    qty: int


@dataclass(frozen=True)
class OrderDetail(OrderSummary):
    items: tuple[OrderItem, ...]


@dataclass(frozen=True)
class Product:
    product_id: int
    sku: str
    name: str
    stock_qty: int


class _Answer(BaseModel):
    # Fields System 1 may add later are ignored.
    model_config = ConfigDict(extra="ignore")


class _Summary(_Answer):
    id: StrictInt
    status: StrictStr
    reference: StrictStr | None = None
    source_company: StrictStr | None = None
    assigned_operator_id: StrictInt | None = None
    updated_at: datetime | None = None

    def to_summary(self) -> OrderSummary:
        return OrderSummary(
            order_id=str(self.id),
            status=self.status,
            reference=self.reference,
            source_company=self.source_company,
            assigned_operator_id=self.assigned_operator_id,
            updated_at=self.updated_at,
        )


class _Page(_Answer):
    items: list[_Summary]
    next_cursor: StrictStr | None = None


class _Item(_Answer):
    product_id: StrictInt
    qty: StrictInt


class _Detail(_Summary):
    items: list[_Item]


class _Product(_Answer):
    id: StrictInt
    sku: StrictStr
    name: StrictStr
    stock_qty: StrictInt


class _Products(RootModel[list[_Product]]):
    pass


class _Login(_Answer):
    access_token: StrictStr


def token_expiry(token: str) -> float | None:
    """The exp of a JWT as a Unix time, or None when the token does not carry a readable one."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        exp = json.loads(base64.urlsafe_b64decode(padded)).get("exp")
    except (ValueError, AttributeError):
        return None
    return float(exp) if isinstance(exp, int | float) and not isinstance(exp, bool) else None


class ServiceSession:
    def __init__(self, http: httpx.AsyncClient, email: str, password: str, clock: Callable[[], float] = time.time):
        self._http = http
        self._email = email
        self._password = password
        self._clock = clock
        self._token: str | None = None
        self._renew_at = 0.0
        self._lock = asyncio.Lock()

    async def token(self, force: bool = False) -> str:
        async with self._lock:
            if force or self._token is None or self._clock() >= self._renew_at:
                await self._login()
            return self._token

    async def _login(self) -> None:
        self._token = None
        if not self._email or not self._password:
            raise ReadUnavailable("service account not configured (WI_SERVICE_EMAIL, WI_SERVICE_PASSWORD)")
        try:
            response = await self._http.post("/auth/login", json={"email": self._email, "password": self._password})
        except httpx.HTTPError as exc:
            raise ReadUnavailable(f"login failed: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise ReadUnavailable(f"login answered {response.status_code}")
        try:
            token = _Login.model_validate(response.json()).access_token
        except (ValueError, ValidationError):
            raise ReadUnavailable("login answer has no access token") from None
        now = self._clock()
        exp = token_expiry(token)
        self._renew_at = exp - RENEW_BEFORE_SECONDS if exp is not None else now + FALLBACK_LIFETIME_SECONDS
        self._token = token


class ReadClient:
    def __init__(self, http: httpx.AsyncClient, session: ServiceSession):
        self._http = http
        self._session = session

    @classmethod
    def from_settings(cls, settings: ReadSettings | None = None) -> "ReadClient":
        settings = settings or ReadSettings()
        http = httpx.AsyncClient(base_url=settings.url.rstrip("/"), timeout=settings.timeout_seconds)
        return cls(http, ServiceSession(http, settings.email, settings.password))

    async def _get(self, path: str, params: dict | None = None) -> httpx.Response | None:
        """The answer to a GET, None for a 404; one new login after a 401."""
        for attempt in range(2):
            token = await self._session.token(force=attempt > 0)
            try:
                response = await self._http.get(path, params=params, headers={"Authorization": f"Bearer {token}"})
            except httpx.HTTPError as exc:
                raise ReadUnavailable(f"GET {path} failed: {type(exc).__name__}") from None
            if response.status_code != 401:
                break
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise ReadUnavailable(f"GET {path} answered {response.status_code}")
        return response

    async def list_orders(self, updated_since: datetime | None = None) -> AsyncIterator[OrderSummary]:
        """Every order changed since updated_since (all when None), newest first, page by page."""
        params: dict[str, str] = {"limit": str(PAGE_SIZE)}
        if updated_since is not None:
            params["updated_since"] = updated_since.isoformat()
        while True:
            response = await self._get("/integrations/orders", params)
            if response is None:
                raise ReadUnavailable("GET /integrations/orders answered 404")
            page = _parse(_Page, response, "/integrations/orders")
            for item in page.items:
                yield item.to_summary()
            if page.next_cursor is None:
                return
            params = {**params, "cursor": page.next_cursor}

    async def get_order(self, order_id: str) -> OrderDetail | None:
        """One order with its items, None when System 1 does not know it."""
        response = await self._get(f"/integrations/orders/{order_id}")
        if response is None:
            return None
        detail = _parse(_Detail, response, "/integrations/orders/{id}")
        summary = detail.to_summary()
        items = tuple(OrderItem(product_id=i.product_id, qty=i.qty) for i in detail.items)
        return OrderDetail(**vars(summary), items=items)

    async def list_products(self) -> list[Product]:
        """Every product System 1 has, in one answer (the endpoint has no pages)."""
        response = await self._get("/integrations/products")
        if response is None:
            raise ReadUnavailable("GET /integrations/products answered 404")
        found = _parse(_Products, response, "/integrations/products").root
        return [Product(product_id=p.id, sku=p.sku, name=p.name, stock_qty=p.stock_qty) for p in found]

    async def aclose(self) -> None:
        await self._http.aclose()


def _parse(model: type[BaseModel], response: httpx.Response, path: str):
    try:
        return model.model_validate(response.json())
    except (ValueError, ValidationError):
        # Field values may come from orders; only the path goes in the error.
        raise ReadUnavailable(f"{path} answer does not match the documented fields") from None
