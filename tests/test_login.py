"""T-012 AC-4: POST /auth/login signs a user in through System 1 and returns only the access token (D-060)."""

import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from adapters.warehouse.identity_client import IdentityClient
from api.main import create_app
from api.routers.auth import get_login_source
from core.config import Settings

BASE = "http://system1.example.com"
EMAIL = "ana@example.com"
PASSWORD = "made-up-password-1"
TOKEN = "made-up-access-token"
REFRESH = "made-up-refresh-token"


class FakeSystem1:
    """Answers /auth/login and /auth/me; records what WI sent."""

    def __init__(self, login: httpx.Response | None = None, me: httpx.Response | None = None, error=None):
        self.login = login or httpx.Response(200, json={"access_token": TOKEN, "refresh_token": REFRESH})
        self.me = me or httpx.Response(200, json={"id": 2, "role": "operator"})
        self.error = error
        self.seen: list[tuple[str, str]] = []
        self.login_body = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append((request.method, request.url.path))
        if self.error:
            raise self.error
        if request.url.path == "/auth/login":
            self.login_body = json.loads(request.content)
            return self.login
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        return self.me


def sign_in(system1: FakeSystem1, body=None, **kwargs) -> httpx.Response:
    app = create_app(Settings(_env_file=None))
    source = IdentityClient(BASE, timeout_seconds=1.0, transport=httpx.MockTransport(system1))
    app.dependency_overrides[get_login_source] = lambda: source
    if not kwargs:
        kwargs = {"json": {"email": EMAIL, "password": PASSWORD} if body is None else body}
    return TestClient(app).post("/auth/login", **kwargs)


@pytest.mark.parametrize("role", ["operator", "admin"])
def test_signs_in_and_returns_only_the_access_token(role):
    system1 = FakeSystem1(me=httpx.Response(200, json={"id": 2, "role": role}))
    response = sign_in(system1)
    assert response.status_code == 200
    assert response.json() == {"access_token": TOKEN}
    assert response.headers["cache-control"] == "no-store"
    assert system1.login_body == {"email": EMAIL, "password": PASSWORD}
    assert system1.seen == [("POST", "/auth/login"), ("GET", "/auth/me")]


# 422 is System 1's answer to a badly formed email or a password of the wrong length.
@pytest.mark.parametrize("status", [401, 403, 422])
def test_wrong_email_or_password_is_401(status):
    system1 = FakeSystem1(login=httpx.Response(status, json={"detail": "internal text"}))
    response = sign_in(system1)
    assert response.status_code == 401
    assert response.json() == {"detail": "wrong email or password"}
    assert system1.seen == [("POST", "/auth/login")]


def test_a_role_without_access_is_403_and_gets_no_token():
    response = sign_in(FakeSystem1(me=httpx.Response(200, json={"id": 9, "role": "customer"})))
    assert response.status_code == 403
    assert TOKEN not in response.text


def test_too_many_logins_is_429_with_the_wait():
    limited = httpx.Response(429, headers={"Retry-After": "42"}, json={"detail": "x"})
    response = sign_in(FakeSystem1(login=limited))
    assert response.status_code == 429
    assert response.headers["retry-after"] == "42"


def test_a_wait_that_is_not_a_number_is_dropped():
    limited = httpx.Response(429, headers={"Retry-After": "soon"})
    response = sign_in(FakeSystem1(login=limited))
    assert response.status_code == 429
    assert "retry-after" not in response.headers


@pytest.mark.parametrize(
    "system1",
    [
        FakeSystem1(login=httpx.Response(500)),
        FakeSystem1(login=httpx.Response(200, text="<html>")),
        FakeSystem1(login=httpx.Response(200, json=["no"])),
        FakeSystem1(login=httpx.Response(200, json={"refresh_token": REFRESH})),
        FakeSystem1(login=httpx.Response(200, json={"access_token": ""})),
        FakeSystem1(me=httpx.Response(500)),
        FakeSystem1(me=httpx.Response(401)),
        FakeSystem1(error=httpx.ConnectError("refused")),
        FakeSystem1(error=httpx.ReadTimeout("slow")),
    ],
)
def test_system_1_down_or_odd_is_503(system1):
    response = sign_in(system1)
    assert response.status_code == 503
    assert response.json() == {"detail": "sign-in unavailable"}


@pytest.mark.parametrize(
    "body",
    [{"password": PASSWORD}, {"email": EMAIL}, {"email": "", "password": PASSWORD}, {"email": 1, "password": PASSWORD}],
)
def test_a_missing_field_is_422_without_repeating_the_password(body):
    system1 = FakeSystem1()
    response = sign_in(system1, body)
    assert response.status_code == 422
    assert PASSWORD not in response.text
    assert system1.seen == []


def test_a_body_that_is_not_json_is_422_without_repeating_it():
    system1 = FakeSystem1()
    response = sign_in(system1, content=f"password={PASSWORD}")
    assert response.status_code == 422
    assert PASSWORD not in response.text
    assert system1.seen == []


@pytest.mark.parametrize(
    "system1",
    [
        FakeSystem1(),
        FakeSystem1(login=httpx.Response(401)),
        FakeSystem1(login=httpx.Response(500, text=PASSWORD)),
        FakeSystem1(error=httpx.ConnectError("refused")),
    ],
)
def test_no_password_token_or_email_in_the_logs(system1, caplog):
    with caplog.at_level(logging.DEBUG):
        sign_in(system1)
    for secret in (PASSWORD, TOKEN, REFRESH, EMAIL):
        assert secret not in caplog.text
