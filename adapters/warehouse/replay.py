"""Full replay: rebuild the projections from every event still kept in Kafka (D-031).

replay() deletes the rows of the projection tables and of processed_events, then reads every topic from
the start with a consumer group that has never read, and projects each event again. dead_letters is kept:
a message dead-lettered again finds its row by position and adds nothing (D-022).

Stop the live reader first: a reader still running would write into the tables while they are rebuilt.
Kafka keeps messages for a limited time. When a topic no longer starts at offset 0, the oldest events are
gone and a rebuild would lose them for good, so replay refuses unless allow_partial=True (D-033).
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient
from sqlalchemy.ext.asyncio import AsyncEngine

from adapters.warehouse.ingest import run_ingest
from adapters.warehouse.kafka_config import KafkaSettings
from adapters.warehouse.lag import kafka_partitions
from adapters.warehouse.projections.tables import order_events_log, orders_projection, stock_projection, sync_state
from core.db.tables import processed_events
from core.deadletter import Sleep

# The rows a replay deletes and rebuilds. processed_events goes too, or every event would be skipped. sync_state
# goes because emptying orders_projection erases the synced order details: the next order sync re-reads them all.
REPLAY_TABLES = (order_events_log, orders_projection, stock_projection, processed_events, sync_state)

# Consumer-only settings the admin client does not take.
_CONSUMER_ONLY = ("group_id", "enable_auto_commit", "auto_offset_reset")

CommittedOffsets = Callable[[KafkaSettings], Awaitable[dict[Any, Any]]]
# The first offset each partition still holds, keyed by "topic/partition".
EarliestOffsets = Callable[[KafkaSettings], Awaitable[dict[str, int]]]


class ReplayRefused(RuntimeError):
    """The settings would not read every event from the start, so nothing was deleted."""


async def kafka_committed_offsets(settings: KafkaSettings) -> dict[Any, Any]:
    """The offsets the group has committed, from the broker; empty for a group that never read."""
    kwargs = {key: value for key, value in settings.consumer_kwargs().items() if key not in _CONSUMER_ONLY}
    admin = AIOKafkaAdminClient(**kwargs)
    await admin.start()
    try:
        return await admin.list_consumer_group_offsets(settings.group_id)
    finally:
        await admin.close()


async def kafka_earliest_offsets(settings: KafkaSettings) -> dict[str, int]:
    """The first offset each partition of settings.topics still holds, read without joining any group.

    Refuses when Kafka does not report a configured topic (unknown, no leader yet, no access): a replay
    without it would delete rows it cannot rebuild (T-008).
    """
    # Partitions from the admin client: consumer.topics() does not keep them, so partitions_for_topic stays empty.
    partitions = await kafka_partitions(settings)
    found = {tp.topic for tp in partitions}
    missing = [topic for topic in settings.topics if topic not in found]
    if missing:
        raise ReplayRefused(
            f"Kafka does not report the topics {', '.join(missing)} (unknown, not ready or no access); "
            "a rebuild without them would lose their events"
        )
    kwargs = {key: value for key, value in settings.consumer_kwargs().items() if key not in _CONSUMER_ONLY}
    consumer = AIOKafkaConsumer(group_id=None, enable_auto_commit=False, **kwargs)
    try:
        await consumer.start()
        offsets = await consumer.beginning_offsets(partitions)
    finally:
        await consumer.stop()
    return {f"{tp.topic}/{tp.partition}": offset for tp, offset in offsets.items()}


async def check_replay_settings(
    settings: KafkaSettings,
    committed: CommittedOffsets,
    earliest: EarliestOffsets,
    allow_partial: bool = False,
) -> None:
    if settings.auto_offset_reset != "earliest":
        raise ReplayRefused("replay needs KAFKA_AUTO_OFFSET_RESET=earliest, or it would skip the oldest events")
    if await committed(settings):
        raise ReplayRefused(
            f"consumer group {settings.group_id!r} has already read some events; give the replay a new group"
        )
    # Read even with allow_partial: a topic Kafka does not report is refused either way.
    earliest_offsets = await earliest(settings)
    if allow_partial:
        return
    trimmed = {where: offset for where, offset in earliest_offsets.items() if offset > 0}
    if trimmed:
        where = ", ".join(f"{name} starts at {offset}" for name, offset in sorted(trimmed.items()))
        raise ReplayRefused(
            f"Kafka no longer holds the oldest events ({where}); a rebuild would lose them for good. "
            "Pass allow_partial=True to rebuild from what is left"
        )


async def reset_projections(engine: AsyncEngine) -> None:
    """Delete every row of REPLAY_TABLES in one transaction: all of them go, or none."""
    async with engine.begin() as conn:
        for table in REPLAY_TABLES:
            await conn.execute(table.delete())


async def replay(
    engine: AsyncEngine,
    settings: KafkaSettings,
    consumer: Any = None,
    sleep: Sleep = asyncio.sleep,
    committed: CommittedOffsets = kafka_committed_offsets,
    earliest: EarliestOffsets = kafka_earliest_offsets,
    allow_partial: bool = False,
) -> None:
    """Check the settings, empty the projections, then read until the source stops (or is cancelled).

    allow_partial=True rebuilds even when Kafka has dropped the oldest events: those are then lost.
    """
    await check_replay_settings(settings, committed, earliest, allow_partial)
    await reset_projections(engine)
    await run_ingest(engine, consumer=consumer, settings=settings, sleep=sleep)
