"""T-006 AC-4, D-031: replay checks its settings, empties the projections and keeps dead_letters."""

import asyncio

import pytest

from adapters.warehouse.kafka_config import KafkaSettings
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


class Untouchable:
    """An engine that fails the test if the replay reaches the database."""

    def begin(self):
        raise AssertionError("replay touched the database after refusing")


def test_replay_deletes_projections_and_processed_events_but_not_dead_letters():
    assert processed_events in REPLAY_TABLES
    assert dead_letters not in REPLAY_TABLES
    assert set(ALL_TABLES) - set(REPLAY_TABLES) == {dead_letters}


def test_replay_refuses_latest_offset_reset():
    with pytest.raises(ReplayRefused, match="earliest"):
        asyncio.run(check_replay_settings(settings(auto_offset_reset="latest"), nothing_committed))


def test_replay_refuses_a_group_with_committed_offsets_before_deleting():
    with pytest.raises(ReplayRefused, match="already read"):
        asyncio.run(replay(Untouchable(), settings(), consumer=FakeConsumer([]), committed=something_committed))


def test_replay_rebuilds_from_the_events_and_keeps_dead_letters():
    url = upgraded_and_emptied(ALL_TABLES)
    # The current state: the order is PICKED, and one old message sits in dead_letters.
    handle(url, audit(1, "OrderStatus.NEW", occurred_at=T1), audit(2, "OrderStatus.PICKED", occurred_at=T2))
    consumer = FakeConsumer(
        [
            FakeMessage(b"garbage", topic="wms.order.audit", offset=0),
            FakeMessage(encode(audit(1, "OrderStatus.NEW", occurred_at=T1)), topic="wms.order.audit", offset=1),
        ]
    )

    async def work(engine):
        await PostgresDeadLetterSink(engine).record(Position("wms.order.audit", 0, 99), b"old", "an older failure")
        await replay(engine, settings(), consumer=consumer, sleep=FakeSleep(), committed=nothing_committed)
        return await tables(engine)

    state = with_engine(url, work)
    # Rebuilt from the one valid event the feed holds; the PICKED row from before is gone.
    assert state["orders"] == [(str(ORDER), "NEW", at(T1))]
    assert state["processed"] == [event_id(1)]
    # The older dead letter is kept; the garbage message is dead-lettered again at its own position.
    assert sorted(offset for offset, _ in state["dead_letters"]) == [0, 99]
