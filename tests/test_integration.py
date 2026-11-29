"""T-006: events sent to a real local Kafka broker reach the projections; a full replay rebuilds them (D-030, D-031).

Each test makes its own topics (a random prefix), so runs never share messages. The events are made up
from the System 1 envelope in docs/architecture.md section 4.
"""

import asyncio
import re

import pytest
from aiokafka import TopicPartition
from aiokafka.admin import AIOKafkaAdminClient, RecordsToDelete

from adapters.warehouse.ingest import run_ingest
from adapters.warehouse.lag import kafka_lag_probe
from adapters.warehouse.replay import ReplayRefused, kafka_earliest_offsets, replay
from tests.dbsupport import upgraded_and_emptied
from tests.kafkasupport import TopicSet, broker_or_skip, check_test_broker, run_until_committed
from tests.test_projections import ALL_TABLES, ORDER, T1, T2, T3, at, audit, event_id, pick, product, stock, tables
from tests.test_projections import run_with_engine as with_engine

# One order through its life: created, stock reserved, picked, stock of product 2 released, shipped.
LIFE = [
    ("wms.order.audit", audit(1, "OrderStatus.NEW", occurred_at=T1)),
    ("wms.stock.reserved", stock(2, "wms.stock.reserved", [product(1, 70), product(2, 9, "SKU-020", "Test Mouse")])),
    ("wms.order.audit", audit(3, "OrderStatus.PICKED", "OrderStatus.NEW", occurred_at=T2)),
    ("wms.pick.completed", pick(4, [{"product_id": 1, "qty": 8}], occurred_at=T2)),
    ("wms.stock.released", stock(5, "wms.stock.released", [product(2, 10, "SKU-020", "Test Mouse")], occurred_at=T3)),
    ("wms.order.audit", audit(6, "OrderStatus.SHIPPED", "OrderStatus.PICKED", occurred_at=T3)),
]


@pytest.fixture
def broker():
    return broker_or_skip()


@pytest.fixture
def db_url():
    return upgraded_and_emptied(ALL_TABLES)


def run(coro):
    return asyncio.run(coro)


async def ingest_all(engine, topics: TopicSet, messages, group=None):
    """Create the topics, send the messages, and read them all with a new consumer group."""
    await topics.create()
    sent = await topics.send(messages)
    settings = topics.settings(group)
    await run_until_committed(run_ingest(engine, settings=settings), topics, settings.group_id, sent)
    return settings, sent


# AC-7: the Kafka tests touch only a local broker


@pytest.mark.parametrize("servers", ["localhost:9092", "127.0.0.1:9092", "kafka:9092", "localhost:9092,kafka:9092"])
def test_local_brokers_are_accepted(servers):
    assert check_test_broker(servers) == servers


@pytest.mark.parametrize(
    "servers", ["wi-kafka.aivencloud.com:12345", "localhost:9092,wi-kafka.aivencloud.com:12345", "10.0.0.5:9092"]
)
def test_refuses_a_non_local_broker(servers):
    with pytest.raises(ValueError, match="local broker"):
        check_test_broker(servers)


def test_missing_broker_fails_in_ci(monkeypatch):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("TEST_KAFKA_BOOTSTRAP_SERVERS", "")
    with pytest.raises(pytest.fail.Exception, match="required in CI"):
        broker_or_skip()


# AC-1: events sent to the broker fill orders, stock and history, and the offsets are committed


def test_produced_events_fill_the_projections(broker, db_url):
    topics = TopicSet(broker)

    async def work(engine):
        try:
            settings, sent = await ingest_all(engine, topics, LIFE)
            return await tables(engine), await topics.committed(settings.group_id), sent
        finally:
            await topics.delete()

    state, committed, sent = with_engine(db_url, work)
    assert state["orders"] == [(str(ORDER), "SHIPPED", at(T3))]
    assert state["stock"] == [
        (1, "SKU-010", "Test Laptop 105", 70, at(T1)),
        (2, "SKU-020", "Test Mouse", 10, at(T3)),
    ]
    assert [row[0] for row in state["history"]] == [event_id(n) for n in range(1, 7)]
    assert [row[2] for row in state["history"]] == [
        "STATUS_CHANGE",
        "wms.stock.reserved",
        "STATUS_CHANGE",
        "wms.pick.completed",
        "wms.stock.released",
        "STATUS_CHANGE",
    ]
    assert state["processed"] == sorted(event_id(n) for n in range(1, 7))
    assert state["dead_letters"] == []
    # The group's saved place is after the last message of each topic, so a restart reads nothing again.
    assert (
        committed
        == sent
        == {
            topics.names["wms.order.audit"]: 3,
            **{topics.names[t]: 1 for t in ["wms.stock.reserved", "wms.pick.completed", "wms.stock.released"]},
        }
    )


# AC-2: the same events delivered again change nothing


def test_redelivered_events_change_nothing(broker, db_url):
    topics = TopicSet(broker)

    async def work(engine):
        try:
            await ingest_all(engine, topics, LIFE + LIFE)
            return await tables(engine)
        finally:
            await topics.delete()

    state = with_engine(db_url, work)
    assert state["orders"] == [(str(ORDER), "SHIPPED", at(T3))]
    assert len(state["history"]) == 6
    assert state["processed"] == sorted(event_id(n) for n in range(1, 7))


# AC-3: a broken message on the broker goes to dead_letters and the reader carries on


def test_bad_message_on_the_broker_is_dead_lettered(broker, db_url):
    topics = TopicSet(broker)
    messages = [("wms.order.audit", b"not json"), ("wms.order.audit", audit(1, "OrderStatus.NEW"))]

    async def work(engine):
        try:
            await ingest_all(engine, topics, messages)
            return await tables(engine)
        finally:
            await topics.delete()

    state = with_engine(db_url, work)
    assert [offset for offset, _ in state["dead_letters"]] == [0]
    assert "not valid JSON" in state["dead_letters"][0][1]
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]


# AC-4: a full replay empties the projections and rebuilds the same rows from the start


def test_full_replay_rebuilds_identical_projections(broker, db_url):
    topics = TopicSet(broker)
    messages = [("wms.order.audit", b"not json"), *LIFE]

    async def work(engine):
        try:
            _, sent = await ingest_all(engine, topics, messages)
            before = await tables(engine)
            settings = topics.settings()
            await run_until_committed(replay(engine, settings), topics, settings.group_id, sent)
            return before, await tables(engine)
        finally:
            await topics.delete()

    before, after = with_engine(db_url, work)
    assert before["orders"] == [(str(ORDER), "SHIPPED", at(T3))]
    assert len(before["dead_letters"]) == 1
    assert after == before


def test_replay_refuses_a_group_that_already_read(broker, db_url):
    topics = TopicSet(broker)

    async def work(engine):
        try:
            settings, _ = await ingest_all(engine, topics, LIFE[:1])
            with pytest.raises(ReplayRefused, match="already read"):
                await replay(engine, settings)
            return await tables(engine)
        finally:
            await topics.delete()

    state = with_engine(db_url, work)
    # Refused before any delete: the projection is still there.
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]


# D-033 on a real broker: every partition is found, and a trimmed topic is refused before any delete


def test_replay_refuses_a_trimmed_topic_on_the_broker(broker, db_url):
    topics = TopicSet(broker)

    async def work(engine):
        try:
            await ingest_all(engine, topics, LIFE[:1] + LIFE[2:3])
            fresh = await kafka_earliest_offsets(topics.settings())
            audit_topic = topics.names["wms.order.audit"]
            # What Kafka retention does to old messages: the first one of the audit topic is gone.
            admin = AIOKafkaAdminClient(bootstrap_servers=broker)
            await admin.start()
            try:
                await admin.delete_records({TopicPartition(audit_topic, 0): RecordsToDelete(before_offset=1)})
            finally:
                await admin.close()
            with pytest.raises(ReplayRefused, match=re.escape(f"{audit_topic}/0 starts at 1")):
                # Bounded: a replay that is not refused would read forever.
                await asyncio.wait_for(replay(engine, topics.settings()), timeout=30)
            return fresh, await tables(engine)
        finally:
            await topics.delete()

    fresh, state = with_engine(db_url, work)
    assert len(fresh) == 4
    assert set(fresh.values()) == {0}
    # Refused before any delete: the projection is still there.
    assert state["orders"] == [(str(ORDER), "PICKED", at(T2))]


# T-007 AC-4: lag read from the real broker counts the unread events, and drops to 0 after ingest


def test_lag_drops_to_zero_after_ingest(broker, db_url):
    topics = TopicSet(broker)
    messages = LIFE[:1] + LIFE[2:3] + LIFE[5:6]

    async def work(engine):
        try:
            await topics.create()
            sent = await topics.send(messages)
            settings = topics.settings()
            probe = kafka_lag_probe(settings)
            before = await probe()
            await run_until_committed(run_ingest(engine, settings=settings), topics, settings.group_id, sent)
            return before, await probe()
        finally:
            await topics.delete()

    before, after = with_engine(db_url, work)
    audit_topic = topics.names["wms.order.audit"]
    assert {(lag.topic, lag.partition): lag.lag for lag in before if lag.lag} == {(audit_topic, 0): 3}
    assert len(before) == 4
    assert sum(lag.lag for lag in after) == 0
