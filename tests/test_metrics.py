"""T-007 AC-3: GET /metrics serves consumer lag and ingest up in the Prometheus text format."""

from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from api.main import create_app
from api.routers.ops import get_ingest_probe
from core.config import Settings
from core.health import PartitionLag


def client_with(probe) -> TestClient:
    app = create_app(Settings(_env_file=None))
    app.dependency_overrides[get_ingest_probe] = lambda: probe
    return TestClient(app)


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
