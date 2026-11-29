"""Full replay: rebuild the projections from every event still kept in Kafka (D-031).

replay() deletes the rows of the projection tables and of processed_events, then reads every topic from
the start with a consumer group that has never read, and projects each event again. dead_letters is kept:
a message dead-lettered again finds its row by position and adds nothing (D-022).

Stop the live reader first: a reader still running would write into the tables while they are rebuilt.
Kafka keeps messages for a limited time, so a replay rebuilds only what the topics still hold.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from aiokafka.admin import AIOKafkaAdminClient
from sqlalchemy.ext.asyncio import AsyncEngine

from adapters.warehouse.ingest import run_ingest
from adapters.warehouse.kafka_config import KafkaSettings
from adapters.warehouse.projections.tables import order_events_log, orders_projection, stock_projection
from core.db.tables import processed_events
from core.deadletter import Sleep

# The rows a replay deletes and rebuilds. processed_events goes too, or every event would be skipped.
REPLAY_TABLES = (order_events_log, orders_projection, stock_projection, processed_events)

# Consumer-only settings the admin client does not take.
_CONSUMER_ONLY = ("group_id", "enable_auto_commit", "auto_offset_reset")

CommittedOffsets = Callable[[KafkaSettings], Awaitable[dict[Any, Any]]]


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


async def check_replay_settings(settings: KafkaSettings, committed: CommittedOffsets) -> None:
    if settings.auto_offset_reset != "earliest":
        raise ReplayRefused("replay needs KAFKA_AUTO_OFFSET_RESET=earliest, or it would skip the oldest events")
    if await committed(settings):
        raise ReplayRefused(
            f"consumer group {settings.group_id!r} has already read some events; give the replay a new group"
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
) -> None:
    """Check the settings, empty the projections, then read until the source stops (or is cancelled)."""
    await check_replay_settings(settings, committed)
    await reset_projections(engine)
    await run_ingest(engine, consumer=consumer, settings=settings, sleep=sleep)
