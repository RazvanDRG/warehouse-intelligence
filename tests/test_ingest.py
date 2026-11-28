"""T-005 AC-9: one function builds the reader with the dead-letter store and the projections."""

import asyncio

from adapters.warehouse.ingest import build_source, run_ingest
from adapters.warehouse.kafka_config import KafkaSettings
from adapters.warehouse.kafka_source import KafkaEventSource
from core.deadletter import PostgresDeadLetterSink
from tests.dbsupport import upgraded_and_emptied
from tests.test_deadletter import FakeSleep
from tests.test_events import FakeConsumer, FakeMessage, encode
from tests.test_projections import ALL_TABLES, ORDER, T1, at, audit, event_id, run_with_engine, tables


def test_build_source_passes_the_postgres_dead_letter_store():
    source = build_source(engine=object(), consumer=FakeConsumer([]))
    assert isinstance(source, KafkaEventSource)
    assert isinstance(source._dead_letters, PostgresDeadLetterSink)


def test_build_source_without_a_consumer_builds_one_from_settings():
    async def build():
        # Building the consumer opens no connection; start() would. _env_file=None keeps a real .env out.
        return build_source(engine=object(), settings=KafkaSettings(_env_file=None, group_id="wi-test"))

    source = asyncio.run(build())
    assert isinstance(source._dead_letters, PostgresDeadLetterSink)
    assert source._consumer._enable_auto_commit is False


def test_ingest_dead_letters_a_bad_message_and_projects_the_next():
    url = upgraded_and_emptied(ALL_TABLES)
    consumer = FakeConsumer(
        [
            FakeMessage(b"garbage", topic="wms.order.audit", offset=0),
            FakeMessage(encode(audit(1, "OrderStatus.NEW")), topic="wms.order.audit", offset=1),
        ]
    )

    async def work(engine):
        await run_ingest(engine, consumer=consumer, sleep=FakeSleep())
        return await tables(engine)

    state = run_with_engine(url, work)
    assert [offset for offset, _ in state["dead_letters"]] == [0]
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]
    assert state["processed"] == [event_id(1)]
    assert consumer.commits == [{("wms.order.audit", 0): 1}, {("wms.order.audit", 0): 2}]
    assert consumer.calls == ["start", "stop"]
