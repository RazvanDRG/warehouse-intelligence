"""T-009 AC-2: identity_client asks System 1's GET /auth/me who a token belongs to (fake System 1, D-041)."""

import asyncio

import httpx
import pytest

from adapters.warehouse.identity_client import IdentityClient
from core.security.identity import Identity, IdentityUnavailable, TokenRefused

BASE = "http://system1.example.com"


def client_answering(handler) -> IdentityClient:
    return IdentityClient(BASE, timeout_seconds=1.0, transport=httpx.MockTransport(handler))


def whoami(client: IdentityClient, token: str) -> Identity:
    async def run():
        try:
            return await client.whoami(token)
        finally:
            await client.aclose()

    return asyncio.run(run())


def test_sends_the_bearer_token_to_auth_me_and_keeps_only_id_and_role():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        body = {"id": 7, "email": "ana@example.com", "role": "admin", "first_name": "Ana", "last_name": "Pop"}
        return httpx.Response(200, json=body)

    identity = whoami(client_answering(handler), "tok-123")
    assert seen == {"url": f"{BASE}/auth/me", "auth": "Bearer tok-123"}
    assert identity == Identity(user_id="7", role="admin")


@pytest.mark.parametrize("status", [401, 403])
def test_401_and_403_mean_the_token_is_refused(status):
    with pytest.raises(TokenRefused):
        whoami(client_answering(lambda request: httpx.Response(status)), "bad")


@pytest.mark.parametrize("status", [404, 500, 502, 503])
def test_other_statuses_mean_system_1_is_unavailable(status):
    with pytest.raises(IdentityUnavailable):
        whoami(client_answering(lambda request: httpx.Response(status)), "tok")


def test_connection_error_means_unavailable():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    with pytest.raises(IdentityUnavailable):
        whoami(client_answering(handler), "tok")


def test_timeout_means_unavailable():
    def handler(request):
        raise httpx.ReadTimeout("too slow")

    with pytest.raises(IdentityUnavailable):
        whoami(client_answering(handler), "tok")


@pytest.mark.parametrize("body", [{"id": 7}, {"role": "admin"}, {"id": 7, "role": ""}, ["not", "an", "object"]])
def test_an_answer_without_id_and_role_means_unavailable(body):
    with pytest.raises(IdentityUnavailable):
        whoami(client_answering(lambda request: httpx.Response(200, json=body)), "tok")


def test_a_body_that_is_not_json_means_unavailable():
    with pytest.raises(IdentityUnavailable):
        whoami(client_answering(lambda request: httpx.Response(200, text="<html>")), "tok")


def test_base_url_with_a_trailing_slash():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"id": 1, "role": "operator"})

    client = IdentityClient(BASE + "/", timeout_seconds=1.0, transport=httpx.MockTransport(handler))
    whoami(client, "tok")
    assert seen["url"] == f"{BASE}/auth/me"
