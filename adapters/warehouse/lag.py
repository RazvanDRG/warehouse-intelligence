"""Consumer lag of the System 1 reader, read from Kafka itself (D-035).

For each partition: the end offset Kafka holds minus the offset the consumer group saved. Both are read
without joining the group, so measuring never disturbs a running reader, wherever it runs.
"""

import asyncio
from collections.abc import Awaitable, Callable

from aiokafka import AIOKafkaConsumer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient
from aiokafka.errors import CoordinatorLoadInProgressError, CoordinatorNotAvailableError

from adapters.warehouse.kafka_config import KafkaSettings
from core.health import LagProbe, PartitionLag

Where = tuple[str, int]
# The first and the end offset Kafka holds for each partition of the configured topics.
PartitionOffsets = Callable[[KafkaSettings], Awaitable[dict[Where, tuple[int, int]]]]
# The offset the group saved for each partition it has read.
GroupOffsets = Callable[[KafkaSettings], Awaitable[dict[Where, int]]]

# The Prometheus name of the per-partition lag that GET /metrics serves.
LAG_METRIC = "wi_kafka_consumer_lag"

# Consumer-only settings the admin client and a group-less consumer do not take.
_CONSUMER_ONLY = ("group_id", "enable_auto_commit", "auto_offset_reset")


def _client_kwargs(settings: KafkaSettings) -> dict:
    return {key: value for key, value in settings.consumer_kwargs().items() if key not in _CONSUMER_ONLY}


async def kafka_partitions(settings: KafkaSettings) -> list[TopicPartition]:
    """The partitions of every configured topic; a topic that does not exist yet has none."""
    admin = AIOKafkaAdminClient(**_client_kwargs(settings))
    try:
        # start() inside the try: a readiness timeout can cancel it halfway, and close() must still run.
        await admin.start()
        # Not consumer.topics(): it fetches the metadata but does not keep it, so partitions_for_topic stays empty.
        described = await admin.describe_topics(list(settings.topics))
    finally:
        await admin.close()
    return [
        TopicPartition(topic["topic"], partition["partition"])
        for topic in described
        if topic["error_code"] == 0
        for partition in sorted(topic["partitions"], key=lambda p: p["partition"])
    ]


async def kafka_partition_offsets(settings: KafkaSettings) -> dict[Where, tuple[int, int]]:
    partitions = await kafka_partitions(settings)
    if not partitions:
        return {}
    consumer = AIOKafkaConsumer(group_id=None, enable_auto_commit=False, **_client_kwargs(settings))
    try:
        await consumer.start()
        first = await consumer.beginning_offsets(partitions)
        end = await consumer.end_offsets(partitions)
    finally:
        await consumer.stop()
    return {(tp.topic, tp.partition): (first[tp], end[tp]) for tp in partitions}


async def kafka_group_offsets(settings: KafkaSettings) -> dict[Where, int]:
    admin = AIOKafkaAdminClient(**_client_kwargs(settings))
    try:
        await admin.start()
        offsets = await admin.list_consumer_group_offsets(settings.group_id)
    except (CoordinatorNotAvailableError, CoordinatorLoadInProgressError):
        # A new broker builds its offsets store on first use; until then no group has saved anything.
        return {}
    finally:
        await admin.close()
    # -1 means the group has no saved offset for that partition.
    return {(tp.topic, tp.partition): meta.offset for tp, meta in offsets.items() if meta.offset >= 0}


def compute_lag(
    offsets: dict[Where, tuple[int, int]], committed: dict[Where, int], auto_offset_reset: str
) -> list[PartitionLag]:
    """Lag per partition, counted from where the reader would read next.

    That is the saved offset while Kafka still holds it; otherwise (never read, or trimmed by retention)
    the reader resets like the consumer does: to the oldest kept message, or to the end with "latest".
    """
    lags = []
    for (topic, partition), (first, end) in sorted(offsets.items()):
        saved = committed.get((topic, partition))
        if saved is not None and first <= saved <= end:
            start = saved
        else:
            start = first if auto_offset_reset == "earliest" else end
        lags.append(PartitionLag(topic, partition, end - start))
    return lags


def kafka_lag_probe(
    settings: KafkaSettings,
    offsets: PartitionOffsets = kafka_partition_offsets,
    committed: GroupOffsets = kafka_group_offsets,
) -> LagProbe | None:
    """A probe for the reader's group, or None when no group is configured (KAFKA_GROUP_ID, D-012)."""
    if not settings.group_id.strip():
        return None

    async def probe() -> list[PartitionLag]:
        held, saved = await asyncio.gather(offsets(settings), committed(settings))
        return compute_lag(held, saved, settings.auto_offset_reset)

    return probe
