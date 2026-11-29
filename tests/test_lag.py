"""T-007 AC-1: consumer lag per partition, from the offsets Kafka holds and the ones the group saved."""

import asyncio

import pytest

from adapters.warehouse import lag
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


# Risk review loop 1: a lag read cancelled by the readiness timeout while connecting still closes its client


class HangingClient:
    """Stands in for the Kafka admin client or consumer: start() never finishes, close and stop are recorded."""

    instances: list["HangingClient"] = []

    def __init__(self, *args, **kwargs):
        self.closed = False
        HangingClient.instances.append(self)

    async def start(self):
        await asyncio.sleep(60)

    async def close(self):
        self.closed = True

    async def stop(self):
        self.closed = True


def cancel_while_connecting(coro):
    async def run():
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(coro, 0.05)

    asyncio.run(run())


@pytest.mark.parametrize("read", ["partitions", "group"])
def test_admin_client_is_closed_when_cancelled_while_connecting(monkeypatch, read):
    HangingClient.instances = []
    monkeypatch.setattr(lag, "AIOKafkaAdminClient", HangingClient)
    target = lag.kafka_partitions if read == "partitions" else lag.kafka_group_offsets
    cancel_while_connecting(target(settings()))
    assert [client.closed for client in HangingClient.instances] == [True]


def test_consumer_is_stopped_when_cancelled_while_connecting(monkeypatch):
    HangingClient.instances = []

    async def one_partition(_settings):
        return [lag.TopicPartition("wms.order.audit", 0)]

    monkeypatch.setattr(lag, "kafka_partitions", one_partition)
    monkeypatch.setattr(lag, "AIOKafkaConsumer", HangingClient)
    cancel_while_connecting(lag.kafka_partition_offsets(settings()))
    assert [client.closed for client in HangingClient.instances] == [True]


def test_real_clients_can_be_closed_without_having_started():
    # The cleanup above relies on this: close() and stop() on a client whose start() never finished.
    async def run():
        kwargs = {"bootstrap_servers": "127.0.0.1:1"}
        await lag.AIOKafkaAdminClient(**kwargs).close()
        await lag.AIOKafkaConsumer(group_id=None, **kwargs).stop()

    asyncio.run(run())
