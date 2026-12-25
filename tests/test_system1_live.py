"""T-010 AC-7, T-011: identity_client and read_client against a running local System 1.

Skipped unless System 1 answers on localhost and the service account is set (WI_SERVICE_EMAIL, WI_SERVICE_PASSWORD).
Read-only: it logs in, asks GET /auth/me, reads one page of orders and the products. Any other host is refused,
so the deployed System 1 is never reached from a test.
"""

import asyncio
from urllib.parse import urlparse

import httpx
import pytest

from adapters.warehouse.identity_client import IdentityClient
from adapters.warehouse.read_client import ReadClient, ReadSettings, ServiceSession

LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def local_settings_or_skip() -> ReadSettings:
    settings = ReadSettings()
    host = urlparse(settings.url).hostname
    if host not in LOCAL_HOSTS:
        pytest.skip(f"live System 1 tests run only against a local System 1, not {host!r}")
    if not settings.email or not settings.password:
        pytest.skip("WI_SERVICE_EMAIL and WI_SERVICE_PASSWORD not set: no service account for the live test")
    try:
        httpx.get(f"{settings.url.rstrip('/')}/docs", timeout=2.0)
    except httpx.HTTPError:
        pytest.skip("no System 1 running locally")
    return settings


def test_service_login_identity_one_order_page_and_products():
    settings = local_settings_or_skip()

    async def run():
        http = httpx.AsyncClient(base_url=settings.url.rstrip("/"), timeout=settings.timeout_seconds)
        session = ServiceSession(http, settings.email, settings.password)
        reader = ReadClient(http, session)
        identity = IdentityClient(settings.url, timeout_seconds=settings.timeout_seconds)
        try:
            token = await session.token()
            who = await identity.whoami(token)
            orders = []
            async for summary in reader.list_orders():
                orders.append(summary)
                if len(orders) >= 5:
                    break
            detail = await reader.get_order(orders[0].order_id) if orders else None
            return who, orders, detail, await reader.list_products()
        finally:
            await identity.aclose()
            await reader.aclose()

    who, orders, detail, products = asyncio.run(run())
    assert who.role == "service"
    assert who.user_id
    if detail is not None:
        assert detail.order_id == orders[0].order_id
        assert all(item.qty > 0 for item in detail.items)
    # list_products has already checked every field's type.
    assert len({product.product_id for product in products}) == len(products)
    assert all(product.sku and product.name for product in products)
