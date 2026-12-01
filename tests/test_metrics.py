"""T-007 AC-3: GET /metrics serves consumer lag and ingest up in the Prometheus text format.

T-009 AC-4 and AC-5: only an admin or Prometheus with the scrape token (METRICS_TOKEN) may read it.
"""

from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from api.main import create_app
from api.routers.ops import get_ingest_probe
from core.config import Settings
from core.health import PartitionLag
from tests.identitysupport import ADMIN, OPERATOR, FakeIdentitySource, use_fake_identity

SCRAPE_TOKEN = "scrape-token-for-tests"


def client_with(probe, headers=ADMIN, identity=None, **settings) -> TestClient:
    app = create_app(Settings(_env_file=None, **settings))
    app.dependency_overrides[get_ingest_probe] = lambda: probe
    use_fake_identity(app, identity)
    return TestClient(app, headers=headers)


def samples(text: str) -> dict:
    return {
        (sample.name, tuple(sorted(sample.labels.items()))): sample.value
        for family in text_string_to_metric_families(text)
        for sample in family.samples
    }


async def two_partitions():
    return [PartitionLag("t.audit", 0, 5), PartitionLag("t.stock", 1, 0)]


async def kafka_down():
    raise ConnectionError("broker at secret-host:9092 refused")


def test_metrics_reports_lag_per_partition():
    response = client_with(two_partitions).get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    values = samples(response.text)
    assert values[("wi_kafka_consumer_lag", (("partition", "0"), ("topic", "t.audit")))] == 5
    assert values[("wi_kafka_consumer_lag", (("partition", "1"), ("topic", "t.stock")))] == 0
    assert values[("wi_ingest_up", ())] == 1


def test_metrics_when_kafka_is_down():
    response = client_with(kafka_down).get("/metrics")
    assert response.status_code == 200
    values = samples(response.text)
    assert values[("wi_ingest_up", ())] == 0
    assert not [name for name, _ in values if name == "wi_kafka_consumer_lag"]
    assert "secret-host" not in response.text


def test_metrics_without_a_configured_group():
    values = samples(client_with(None).get("/metrics").text)
    assert values[("wi_ingest_up", ())] == 0


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_metrics_without_a_token_is_401():
    assert client_with(two_partitions, headers=None).get("/metrics").status_code == 401


def test_metrics_for_an_operator_is_403():
    assert client_with(two_partitions, headers=OPERATOR).get("/metrics").status_code == 403


def test_metrics_with_the_scrape_token_is_200_without_asking_system_1():
    source = FakeIdentitySource(down=True)
    client = client_with(two_partitions, headers=bearer(SCRAPE_TOKEN), identity=source, metrics_token=SCRAPE_TOKEN)
    response = client.get("/metrics")
    assert response.status_code == 200
    assert samples(response.text)[("wi_ingest_up", ())] == 1
    assert source.calls == []


def test_metrics_with_a_wrong_scrape_token_is_401():
    client = client_with(two_partitions, headers=bearer("wrong-token"), metrics_token=SCRAPE_TOKEN)
    assert client.get("/metrics").status_code == 401


def test_without_metrics_token_set_no_scrape_token_is_accepted():
    # An empty METRICS_TOKEN must never match an empty or missing bearer.
    client = client_with(two_partitions, headers=bearer(SCRAPE_TOKEN))
    assert client.get("/metrics").status_code == 401
    assert client_with(two_partitions, headers={"Authorization": "Bearer "}).get("/metrics").status_code == 401


def test_admin_still_gets_metrics_when_a_scrape_token_is_set():
    assert client_with(two_partitions, metrics_token=SCRAPE_TOKEN).get("/metrics").status_code == 200
