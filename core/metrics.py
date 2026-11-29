"""Prometheus text for GET /metrics (D-034).

Each scrape builds a fresh registry from the ingest status read at that moment, so a partition that is gone
never leaves a stale value behind.
"""

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Gauge, generate_latest

from core.health import IngestStatus

CONTENT_TYPE = CONTENT_TYPE_LATEST


def render_metrics(ingest: IngestStatus, lag_metric: str) -> bytes:
    """lag_metric names the per-partition lag gauge; the adapter of the event feed chooses it."""
    registry = CollectorRegistry()
    up = Gauge("wi_ingest_up", "1 when the consumer lag could be read from the event feed, else 0", registry=registry)
    up.set(1 if ingest.lag is not None else 0)
    lag = Gauge(
        lag_metric,
        "Messages the reader has not handled yet, per topic partition",
        ["topic", "partition"],
        registry=registry,
    )
    for partition in ingest.partitions:
        lag.labels(topic=partition.topic, partition=str(partition.partition)).set(partition.lag)
    return generate_latest(registry)
