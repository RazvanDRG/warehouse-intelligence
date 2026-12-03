"""T-006 AC-4, D-031: replay checks its settings, empties the projections and keeps dead_letters."""

import asyncio
import re

import pytest
from aiokafka import TopicPartition

import adapters.warehouse.replay as replay_module
from adapters.warehouse.kafka_config import KafkaSettings
from adapters.warehouse.projections.tables import sync_state
from adapters.warehouse.replay import REPLAY_TABLES, ReplayRefused, check_replay_settings, replay
from core.db.tables import dead_letters, processed_events
from core.deadletter import PostgresDeadLetterSink
from core.events import Position
from tests.dbsupport import upgraded_and_emptied
from tests.test_deadletter import FakeSleep
from tests.test_events import FakeConsumer, FakeMessage, encode
from tests.test_projections import ALL_TABLES, ORDER, T1, T2, at, audit, event_id, handle, tables
from tests.test_projections import run_with_engine as with_engine


def settings(**kw) -> KafkaSettings:
    return KafkaSettings(_env_file=None, group_id="wi-replay-test", **kw)


async def nothing_committed(_settings):
    return {}


async def something_committed(_settings):
    return {("wms.order.audit", 0): 5}


async def from_the_start(_settings):
    return {"wms.order.audit/0": 0, "wms.stock.reserved/0": 0}


async def trimmed(_settings):
    # Kafka has dropped the first 120 messages of one topic (retention).
    return {"wms.order.audit/0": 120, "wms.stock.reserved/0": 0}


class Untouchable:
    """An engine that fails the test if the replay reaches the database."""

    def begin(self):
        raise AssertionError("replay touched the database after refusing")


def test_replay_deletes_projections_and_processed_events_but_not_dead_letters():
    assert processed_events in REPLAY_TABLES
    assert dead_letters not in REPLAY_TABLES
    assert set(ALL_TABLES) - set(REPLAY_TABLES) == {dead_letters}
    # T-010 AC-9: the replay erases the synced order details, so the sync must forget its last run too.
    assert sync_state in REPLAY_TABLES


def test_replay_refuses_latest_offset_reset():
    with pytest.raises(ReplayRefused, match="earliest"):
        asyncio.run(check_replay_settings(settings(auto_offset_reset="latest"), nothing_committed, from_the_start))


def test_replay_refuses_a_group_with_committed_offsets_before_deleting():
    with pytest.raises(ReplayRefused, match="already read"):
        asyncio.run(
            replay(
                Untouchable(),
                settings(),
                consumer=FakeConsumer([]),
                committed=something_committed,
                earliest=from_the_start,
            )
        )


# D-033: a topic Kafka has already trimmed is not rebuilt, unless allow_partial says so


def test_replay_refuses_when_kafka_dropped_the_oldest_events_before_deleting():
    with pytest.raises(ReplayRefused, match=r"wms\.order\.audit/0 starts at 120") as refused:
        asyncio.run(
            replay(Untouchable(), settings(), consumer=FakeConsumer([]), committed=nothing_committed, earliest=trimmed)
        )
    assert "allow_partial=True" in str(refused.value)
    assert "stock.reserved" not in str(refused.value)


def test_allow_partial_accepts_trimmed_topics():
    asyncio.run(check_replay_settings(settings(), nothing_committed, trimmed, allow_partial=True))


def test_allow_partial_still_refuses_a_group_that_already_read():
    with pytest.raises(ReplayRefused, match="already read"):
        asyncio.run(check_replay_settings(settings(), something_committed, trimmed, allow_partial=True))


# T-008: a configured topic Kafka does not report (typo, no access, not created yet) refuses the replay


def found_only(*topics):
    async def partitions(_settings):
        return [TopicPartition(topic, 0) for topic in topics]

    return partitions


@pytest.mark.parametrize("allow_partial", [False, True])
@pytest.mark.parametrize("found", [(), ("wms.order.audit", "wms.stock.reserved")])
def test_replay_refuses_a_topic_kafka_does_not_report_before_deleting(monkeypatch, found, allow_partial):
    monkeypatch.setattr(replay_module, "kafka_partitions", found_only(*found))
    with pytest.raises(ReplayRefused, match=re.escape("wms.pick.completed")) as refused:
        asyncio.run(
            replay(
                Untouchable(),
                settings(),
                consumer=FakeConsumer([]),
                committed=nothing_committed,
                allow_partial=allow_partial,
            )
        )
    assert "wms.stock.released" in str(refused.value)
    for topic in found:
        assert topic not in str(refused.value)


def test_replay_rebuilds_from_the_events_and_keeps_dead_letters():
    url = upgraded_and_emptied((*ALL_TABLES, sync_state))
    # The current state: the order is PICKED, one old message sits in dead_letters, the order sync ran once.
    handle(url, audit(1, "OrderStatus.NEW", occurred_at=T1), audit(2, "OrderStatus.PICKED", occurred_at=T2))

    async def synced(engine):
        async with engine.begin() as conn:
            await conn.execute(sync_state.insert().values(name="orders", last_updated_at=at(T2)))

    with_engine(url, synced)
    consumer = FakeConsumer(
        [
            FakeMessage(b"garbage", topic="wms.order.audit", offset=0),
            FakeMessage(encode(audit(1, "OrderStatus.NEW", occurred_at=T1)), topic="wms.order.audit", offset=1),
        ]
    )

    async def work(engine):
        await PostgresDeadLetterSink(engine).record(Position("wms.order.audit", 0, 99), b"old", "an older failure")
        await replay(
            engine,
            settings(),
            consumer=consumer,
            sleep=FakeSleep(),
            committed=nothing_committed,
            earliest=from_the_start,
        )
        state = await tables(engine)
        async with engine.connect() as conn:
            state["sync_state"] = (await conn.execute(sync_state.select())).all()
        return state

    state = with_engine(url, work)
    # T-010 AC-9: the next order sync re-reads every order.
    assert state["sync_state"] == []
    # Rebuilt from the one valid event the feed holds; the PICKED row from before is gone.
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]
    assert state["processed"] == [event_id(1)]
    # The older dead letter is kept; the garbage message is dead-lettered again at its own position.
    assert sorted(offset for offset, _ in state["dead_letters"]) == [0, 99]
