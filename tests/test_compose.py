from pathlib import Path

import yaml

COMPOSE = Path(__file__).resolve().parent.parent / "infra" / "docker-compose.yml"
PROMETHEUS = COMPOSE.parent / "prometheus" / "prometheus.yml"
SYSTEM_1_HOST_PORTS = {"5432", "8000"}
EXPECTED_HOST_PORTS = {
    "api": "8001",
    "postgres": "5433",
    "redis": "6379",
    "prometheus": "9090",
    "grafana": "3000",
    "kafka": "9092",
}


def services() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


def host_ports(service: dict) -> set[str]:
    # "127.0.0.1:6379:6379" or "6379:6379": the host port is second to last.
    return {str(p).split(":")[-2] for p in service.get("ports", [])}


def test_compose_has_all_services_on_expected_ports():
    defined = services()
    for name, port in EXPECTED_HOST_PORTS.items():
        assert name in defined, f"missing service {name}"
        assert port in host_ports(defined[name]), f"{name} should publish host port {port}"


def test_postgres_has_pgvector():
    assert "pgvector" in services()["postgres"]["image"]


def test_kafka_is_the_free_apache_image():
    # D-030: a single local broker, no paid service.
    assert services()["kafka"]["image"].startswith("apache/kafka:")


def test_ports_bound_to_localhost_only():
    for name, service in services().items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} publishes {port} on every network interface"


def test_prometheus_scrapes_the_api_metrics():
    # T-007 AC-5: inside compose the api service listens on 8000; /metrics is the default path.
    config = yaml.safe_load(PROMETHEUS.read_text(encoding="utf-8"))
    jobs = {job["job_name"]: job for job in config["scrape_configs"]}
    api = jobs["warehouse-intelligence"]
    assert api.get("metrics_path", "/metrics") == "/metrics"
    assert [t for c in api["static_configs"] for t in c["targets"]] == ["api:8000"]


def test_no_port_clash_with_system_1():
    for name, service in services().items():
        assert not host_ports(service) & SYSTEM_1_HOST_PORTS, f"{name} uses a System 1 port"


def test_prometheus_sends_the_scrape_token_from_a_compose_secret():
    # T-009 AC-5, D-045: the token comes from METRICS_TOKEN in .env, never from a file in git.
    config = yaml.safe_load(PROMETHEUS.read_text(encoding="utf-8"))
    api = {job["job_name"]: job for job in config["scrape_configs"]}["warehouse-intelligence"]
    assert api["authorization"] == {"type": "Bearer", "credentials_file": "/run/secrets/metrics_token"}
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert compose["secrets"]["metrics_token"] == {"environment": "METRICS_TOKEN"}
    assert "metrics_token" in compose["services"]["prometheus"]["secrets"]
    assert "METRICS_TOKEN" in compose["services"]["api"]["environment"]
