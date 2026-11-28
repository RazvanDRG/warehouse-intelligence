"""The System 1 event reader, assembled: Kafka source, dead-letter store, duplicate check, projections."""

import asyncio
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from adapters.warehouse.kafka_config import KafkaSettings
from adapters.warehouse.kafka_source import KafkaEventSource
from adapters.warehouse.projections.handlers import project
from core.deadletter import PostgresDeadLetterSink, Sleep
from core.events import EventHandler
from core.idempotency import idempotent


def build_source(
    engine: AsyncEngine, consumer: Any = None, settings: KafkaSettings | None = None, sleep: Sleep = asyncio.sleep
) -> KafkaEventSource:
    """The reader with the Postgres dead-letter store; a consumer from settings when none is given."""
    dead_letters = PostgresDeadLetterSink(engine)
    if consumer is None:
        return KafkaEventSource.from_settings(settings, dead_letters=dead_letters)
    return KafkaEventSource(consumer, dead_letters=dead_letters, sleep=sleep)


def build_handler(engine: AsyncEngine) -> EventHandler:
    return idempotent(engine, project)


async def run_ingest(
    engine: AsyncEngine, consumer: Any = None, settings: KafkaSettings | None = None, sleep: Sleep = asyncio.sleep
) -> None:
    """Read every event and project it, until the source stops (an outage, or the end of a test feed)."""
    await build_source(engine, consumer, settings, sleep).consume(build_handler(engine))
