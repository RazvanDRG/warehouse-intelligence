import asyncio

from fastapi.testclient import TestClient

from api.main import create_app
from api.routers.ops import get_ingest_probe, get_readiness_checks
from core.config import Settings
from core.health import PartitionLag
from tests.identitysupport import ADMIN, OPERATOR, FakeIdentitySource, use_fake_identity


async def ok() -> None:
    return None


async def down() -> None:
    raise ConnectionError("connection refused")


async def no_lag():
    return [PartitionLag("t.audit", 0, 0)]


def client_with(checks: dict, probe=no_lag, headers=ADMIN, identity=None, **settings) -> TestClient:
    # Calls come from an admin unless a test says otherwise (T-009 AC-4).
    app = create_app(Settings(_env_file=None, **settings))
    app.dependency_overrides[get_readiness_checks] = lambda: checks
    app.dependency_overrides[get_ingest_probe] = lambda: probe
    use_fake_identity(app, identity)
    return TestClient(app, headers=headers)


INGEST_OK = {"status": "ok", "lag": 0}


def test_live_ok():
    # No overrides and no lifespan: live must answer without any dependency.
    response = TestClient(create_app()).get("/ops/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_ok():
    response = client_with({"postgres": ok, "redis": ok}).get("/ops/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}, "ingest": INGEST_OK}


def test_ready_postgres_down():
    response = client_with({"postgres": down, "redis": ok}).get("/ops/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"postgres": "down", "redis": "ok"},
        "ingest": INGEST_OK,
    }


def test_ready_redis_down():
    response = client_with({"postgres": ok, "redis": down}).get("/ops/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"postgres": "ok", "redis": "down"},
        "ingest": INGEST_OK,
    }


def test_ready_does_not_leak_error_text():
    response = client_with({"postgres": down, "redis": ok}).get("/ops/ready")
    assert "connection refused" not in response.text


# T-007 AC-2: ingest status is reported, but only Postgres and Redis decide 200 or 503 (D-035)


def test_ingest_lag_is_the_total_over_partitions():
    async def some_lag():
        return [PartitionLag("t.audit", 0, 3), PartitionLag("t.stock", 0, 4)]

    response = client_with({"postgres": ok, "redis": ok}, some_lag).get("/ops/ready")
    assert response.status_code == 200
    assert response.json()["ingest"] == {"status": "ok", "lag": 7}


def test_ingest_lag_at_the_threshold_is_still_ok():
    async def at_threshold():
        return [PartitionLag("t.audit", 0, 10)]

    response = client_with({"postgres": ok, "redis": ok}, at_threshold, ingest_lag_threshold=10).get("/ops/ready")
    assert response.json()["ingest"] == {"status": "ok", "lag": 10}


def test_ingest_lagging_above_the_threshold_keeps_ready():
    async def behind():
        return [PartitionLag("t.audit", 0, 11)]

    response = client_with({"postgres": ok, "redis": ok}, behind, ingest_lag_threshold=10).get("/ops/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"postgres": "ok", "redis": "ok"},
        "ingest": {"status": "lagging", "lag": 11},
    }


def test_ingest_down_keeps_ready_and_hides_the_error():
    async def kafka_down():
        raise ConnectionError("broker at secret-host:9092 refused")

    response = client_with({"postgres": ok, "redis": ok}, kafka_down).get("/ops/ready")
    assert response.status_code == 200
    assert response.json()["ingest"] == {"status": "down", "lag": None}
    assert "secret-host" not in response.text


def test_ingest_slower_than_the_timeout_is_down():
    async def hangs():
        await asyncio.sleep(5)
        return []

    response = client_with({"postgres": ok, "redis": ok}, hangs, readiness_timeout_seconds=0.05).get("/ops/ready")
    assert response.json()["ingest"] == {"status": "down", "lag": None}


def test_ingest_not_configured_without_a_group():
    response = client_with({"postgres": ok, "redis": ok}, None).get("/ops/ready")
    assert response.status_code == 200
    assert response.json()["ingest"] == {"status": "not_configured", "lag": None}


def test_default_lag_threshold_is_1000():
    assert Settings(_env_file=None).ingest_lag_threshold == 1000


# T-009 AC-4: /ops/ready is admin only; /ops/live stays open.


def test_ready_without_a_token_is_401():
    response = client_with({"postgres": ok, "redis": ok}, headers=None).get("/ops/ready")
    assert response.status_code == 401
    assert "checks" not in response.text


def test_ready_for_an_operator_is_403():
    response = client_with({"postgres": ok, "redis": ok}, headers=OPERATOR).get("/ops/ready")
    assert response.status_code == 403


def test_ready_when_system_1_cannot_check_the_token_is_503():
    source = FakeIdentitySource(down=True)
    response = client_with({"postgres": ok, "redis": ok}, identity=source).get("/ops/ready")
    assert response.status_code == 503
    assert "checks" not in response.text


def test_live_needs_no_token():
    source = FakeIdentitySource(down=True)
    response = client_with({"postgres": down, "redis": down}, headers=None, identity=source).get("/ops/live")
    assert response.status_code == 200
    assert source.calls == []
