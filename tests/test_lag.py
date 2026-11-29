"""T-007 AC-1: consumer lag per partition, from the offsets Kafka holds and the ones the group saved."""

import asyncio

import pytest

from adapters.warehouse.kafka_config import KafkaSettings
from adapters.warehouse.lag import compute_lag, kafka_lag_probe
from core.health import PartitionLag

AUDIT = ("wms.order.audit", 0)
STOCK = ("wms.stock.reserved", 0)


def settings(**kw) -> KafkaSettings:
    return KafkaSettings(_env_file=None, **{"group_id": "wi-lag-test", **kw})


def test_lag_is_end_minus_saved_offset():
    lags = compute_lag({AUDIT: (0, 10), STOCK: (0, 4)}, {AUDIT: 7, STOCK: 4}, "earliest")
    assert lags == [PartitionLag("wms.order.audit", 0, 3), PartitionLag("wms.stock.reserved", 0, 0)]


def test_partition_never_read_counts_from_the_oldest_kept_message():
    # Kafka dropped the first 20 messages; a new group starts reading at 20.
    assert compute_lag({AUDIT: (20, 50)}, {}, "earliest") == [PartitionLag("wms.order.audit", 0, 30)]


def test_partition_never_read_with_latest_starts_at_the_end():
    assert compute_lag({AUDIT: (0, 50)}, {}, "latest") == [PartitionLag("wms.order.audit", 0, 0)]


def test_saved_offset_already_trimmed_counts_from_the_oldest_kept_message():
    # The group saved 5, but Kafka now starts at 20: the reader resets to 20.
    assert compute_lag({AUDIT: (20, 50)}, {AUDIT: 5}, "earliest") == [PartitionLag("wms.order.audit", 0, 30)]


def test_offsets_of_topics_not_in_the_settings_are_ignored():
    assert compute_lag({AUDIT: (0, 2)}, {AUDIT: 1, ("other.topic", 0): 99}, "earliest") == [
        PartitionLag("wms.order.audit", 0, 1)
    ]


def test_lags_are_sorted_by_topic_and_partition():
    lags = compute_lag({STOCK: (0, 1), ("wms.order.audit", 1): (0, 1), AUDIT: (0, 1)}, {}, "earliest")
    assert [(lag.topic, lag.partition) for lag in lags] == [
        ("wms.order.audit", 0),
        ("wms.order.audit", 1),
        ("wms.stock.reserved", 0),
    ]


def test_no_probe_without_a_group():
    assert kafka_lag_probe(settings(group_id="")) is None


def test_probe_combines_both_offset_reads():
    seen = []

    async def offsets(s):
        seen.append(("offsets", s.group_id))
        return {AUDIT: (0, 9)}

    async def committed(s):
        seen.append(("committed", s.group_id))
        return {AUDIT: 4}

    probe = kafka_lag_probe(settings(), offsets=offsets, committed=committed)
    assert asyncio.run(probe()) == [PartitionLag("wms.order.audit", 0, 5)]
    assert sorted(seen) == [("committed", "wi-lag-test"), ("offsets", "wi-lag-test")]


def test_probe_raises_when_kafka_cannot_be_reached():
    async def offsets(_s):
        raise ConnectionError("broker down")

    async def committed(_s):
        return {}

    probe = kafka_lag_probe(settings(), offsets=offsets, committed=committed)
    with pytest.raises(ConnectionError):
        asyncio.run(probe())
