"""T-009 AC-3: require_role checks the token with the identity source, caches answers and fails closed (D-039)."""

from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from core.security.auth import require_role
from core.security.identity import Identity
from core.security.token_cache import TokenCache
from tests.identitysupport import ADMIN, OPERATOR, FakeIdentitySource, use_fake_identity


def app_with(source: FakeIdentitySource) -> TestClient:
    app = FastAPI()
    app.state.token_cache = TokenCache()

    @app.get("/admin-only")
    async def admin_only(identity: Annotated[Identity, Depends(require_role("admin"))]) -> dict:
        return {"user_id": identity.user_id, "role": identity.role}

    use_fake_identity(app, source)
    return TestClient(app)


def test_admin_gets_in_and_sees_who_they_are():
    response = app_with(FakeIdentitySource()).get("/admin-only", headers=ADMIN)
    assert response.status_code == 200
    assert response.json() == {"user_id": "1", "role": "admin"}


def test_no_token_is_401_and_system_1_is_not_asked():
    source = FakeIdentitySource()
    response = app_with(source).get("/admin-only")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert source.calls == []


def test_a_header_that_is_not_bearer_is_401():
    source = FakeIdentitySource()
    response = app_with(source).get("/admin-only", headers={"Authorization": "Basic YWRtaW46YWRtaW4="})
    assert response.status_code == 401
    assert source.calls == []


def test_refused_token_is_401():
    response = app_with(FakeIdentitySource()).get("/admin-only", headers={"Authorization": "Bearer nobody"})
    assert response.status_code == 401


def test_wrong_role_is_403():
    response = app_with(FakeIdentitySource()).get("/admin-only", headers=OPERATOR)
    assert response.status_code == 403


def test_system_1_down_is_503_never_a_pass():
    response = app_with(FakeIdentitySource(down=True)).get("/admin-only", headers=ADMIN)
    assert response.status_code == 503
    assert "System 1 did not answer" not in response.text


def test_second_call_is_answered_from_the_cache():
    source = FakeIdentitySource()
    client = app_with(source)
    assert client.get("/admin-only", headers=ADMIN).status_code == 200
    assert client.get("/admin-only", headers=ADMIN).status_code == 200
    assert source.calls == ["admin-token"]


def test_a_refusal_is_not_cached():
    source = FakeIdentitySource()
    client = app_with(source)
    headers = {"Authorization": "Bearer fixed-later"}
    assert client.get("/admin-only", headers=headers).status_code == 401
    # The user logs in again and the same token becomes valid: it works at once.
    source.known["fixed-later"] = Identity(user_id="3", role="admin")
    assert client.get("/admin-only", headers=headers).status_code == 200
    assert source.calls == ["fixed-later", "fixed-later"]


def test_an_outage_is_not_cached():
    source = FakeIdentitySource(down=True)
    client = app_with(source)
    assert client.get("/admin-only", headers=ADMIN).status_code == 503
    source.down = False
    assert client.get("/admin-only", headers=ADMIN).status_code == 200


def test_wrong_role_is_cached_as_an_identity_so_system_1_is_asked_once():
    source = FakeIdentitySource()
    client = app_with(source)
    assert client.get("/admin-only", headers=OPERATOR).status_code == 403
    assert client.get("/admin-only", headers=OPERATOR).status_code == 403
    assert source.calls == ["operator-token"]
