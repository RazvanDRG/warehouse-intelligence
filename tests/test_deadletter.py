"""T-004: unreadable messages and handlers that keep failing go to dead_letters; a database outage stops."""

import asyncio
import errno
import socket
import ssl

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import create_async_engine

from adapters.warehouse.kafka_source import KafkaEventSource
from core.db.tables import dead_letters, processed_events
from core.deadletter import HANDLER_TIMEOUT, DeadLetterSink, PermanentError, PostgresDeadLetterSink, is_outage
from core.events import Position
from core.idempotency import idempotent
from tests.dbsupport import alembic_config, database_url_or_skip
from tests.test_events import EVENT_ID, FakeConsumer, FakeMessage, encode, envelope

TOPIC = "wms.pick.completed"
OTHER_ID = "5d2a7e40-9c1b-4f3e-8a6d-1e2f3a4b5c6d"


class FakeSink:
    """Stands in for the dead_letters table: records every call, or fails when asked to."""

    def __init__(self, log=None, fail=False):
        self.records = []
        self.log = log if log is not None else []
        self.fail = fail

    async def record(self, position, payload, error):
        if self.fail:
            self.log.append("dead letter failed")
            raise RuntimeError("dead_letters write failed")
        self.log.append("dead letter")
        self.records.append((position, payload, error))


class FakeSleep:
    """Records each wait instead of sleeping."""

    def __init__(self):
        self.waits = []

    async def __call__(self, seconds):
        self.waits.append(seconds)


class LoggingConsumer(FakeConsumer):
    def __init__(self, messages, log):
        super().__init__(messages)
        self.log = log

    async def commit(self, offsets):
        self.log.append("offset commit")
        await super().commit(offsets)


def run(consumer, handler, sink, sleep=None):
    source = KafkaEventSource(consumer, dead_letters=sink, sleep=sleep or FakeSleep())
    asyncio.run(source.consume(handler))


def recording_handler(seen):
    async def handler(event):
        seen.append(event.event_id)

    return handler


def test_postgres_sink_is_a_dead_letter_sink():
    assert isinstance(PostgresDeadLetterSink(None), DeadLetterSink)


# AC-2: unreadable messages are dead-lettered and the consumer moves on


@pytest.mark.parametrize(
    ("value", "error_part"),
    [
        (b'{"event_id": ', "JSON"),
        (encode({k: v for k, v in envelope().items() if k != "event_id"}), "event_id"),
        (encode(envelope(order_id=[1, 2])), "order_id"),
        # T-005 AC-11: deep nesting is dead-lettered instead of stopping the reader.
        (b"[" * 100_000 + b"]" * 100_000, "nested"),
    ],
    ids=["broken-json", "missing-field", "wrong-type", "deeply-nested"],
)
def test_unreadable_message_is_dead_lettered_and_consumer_continues(value, error_part):
    consumer = FakeConsumer(
        [FakeMessage(value, partition=1, offset=4), FakeMessage(encode(envelope()), partition=1, offset=5)]
    )
    sink, seen = FakeSink(), []

    run(consumer, recording_handler(seen), sink)

    assert len(sink.records) == 1
    position, payload, error = sink.records[0]
    assert position == Position(TOPIC, 1, 4)
    assert payload == value
    assert error_part in error
    assert seen == [EVENT_ID]
    assert consumer.commits == [{(TOPIC, 1): 5}, {(TOPIC, 1): 6}]
    assert consumer.calls == ["start", "stop"]


def test_dead_letter_is_saved_before_the_offset_commit():
    log = []
    consumer = LoggingConsumer([FakeMessage(b"garbage")], log)

    run(consumer, recording_handler([]), FakeSink(log))

    assert log == ["dead letter", "offset commit"]


# AC-3: a tombstone (no value) is dead-lettered with payload NULL


def test_tombstone_is_dead_lettered_with_no_payload():
    consumer = FakeConsumer([FakeMessage(None, offset=0), FakeMessage(encode(envelope()), offset=1)])
    sink, seen = FakeSink(), []

    run(consumer, recording_handler(seen), sink)

    assert [(p, v) for p, v, _ in sink.records] == [(Position(TOPIC, 0, 0), None)]
    assert "no value" in sink.records[0][2]
    assert seen == [EVENT_ID]
    assert consumer.commits == [{(TOPIC, 0): 1}, {(TOPIC, 0): 2}]


# AC-4: a handler that fails once is retried and nothing is dead-lettered


def test_handler_retried_after_one_failure():
    consumer = FakeConsumer([FakeMessage(encode(envelope()), offset=3)])
    sink, sleep, calls = FakeSink(), FakeSleep(), []

    async def flaky(event):
        calls.append(event.event_id)
        if len(calls) == 1:
            raise RuntimeError("first try broke")

    run(consumer, flaky, sink, sleep)

    assert calls == [EVENT_ID, EVENT_ID]
    assert sleep.waits == [0.5]
    assert sink.records == []
    assert consumer.commits == [{(TOPIC, 0): 4}]


# AC-5: a handler that fails on all 3 tries is dead-lettered, then the consumer continues


def test_handler_failing_every_try_is_dead_lettered():
    value = encode(envelope())
    consumer = FakeConsumer([FakeMessage(value, offset=0), FakeMessage(encode(envelope(event_id=OTHER_ID)), offset=1)])
    sink, sleep, calls = FakeSink(), FakeSleep(), []

    async def handler(event):
        calls.append(event.event_id)
        if event.event_id == EVENT_ID:
            raise ValueError(f"try {calls.count(EVENT_ID)} broke")

    run(consumer, handler, sink, sleep)

    assert calls == [EVENT_ID, EVENT_ID, EVENT_ID, OTHER_ID]
    assert sleep.waits == [0.5, 1.0]
    assert len(sink.records) == 1
    position, payload, error = sink.records[0]
    assert (position, payload) == (Position(TOPIC, 0, 0), value)
    assert "try 3 broke" in error
    assert "ValueError" in error
    assert consumer.commits == [{(TOPIC, 0): 1}, {(TOPIC, 0): 2}]


# AC-6: a database outage, or a failed dead_letters write, stops the consumer


class DriverError(Exception):
    """Stands in for a driver error that carries a Postgres SQLSTATE code."""

    def __init__(self, sqlstate):
        super().__init__(f"server said {sqlstate}")
        self.sqlstate = sqlstate


class WrappedDriverError(Exception):
    """A driver error whose code sits only on the native error it wraps."""

    def __init__(self, sqlstate):
        super().__init__("wrapped")
        self.__cause__ = DriverError(sqlstate)


def driver_error(orig, invalidated=False):
    # A plain DBAPIError, the way some drivers report every server error.
    return DBAPIError("SELECT 1", {}, orig, connection_invalidated=invalidated)


@pytest.mark.parametrize(
    "outage",
    [
        OperationalError("SELECT 1", {}, ConnectionRefusedError("refused")),
        ConnectionRefusedError("refused"),
        PoolTimeoutError("no free connection in the pool"),
        driver_error(DriverError("57P01")),
        driver_error(DriverError("57P03")),
        driver_error(DriverError("53300")),
        driver_error(DriverError("08006")),
        driver_error(WrappedDriverError("57P01")),
        driver_error(Exception("connection lost"), invalidated=True),
    ],
    ids=[
        "sqlalchemy-operational",
        "connection-refused",
        "pool-timeout",
        "admin-shutdown",
        "cannot-connect-now",
        "too-many-connections",
        "connection-failure",
        "code-on-wrapped-error",
        "connection-invalidated",
    ],
)
def test_database_outage_stops_without_dead_letter(outage):
    consumer = FakeConsumer([FakeMessage(encode(envelope())), FakeMessage(encode(envelope(event_id=OTHER_ID)))])
    sink, calls = FakeSink(), []

    async def handler(event):
        calls.append(event.event_id)
        raise outage

    with pytest.raises(type(outage)):
        run(consumer, handler, sink)

    assert calls == [EVENT_ID]
    assert sink.records == []
    assert consumer.commits == []
    assert consumer.calls == ["start", "stop"]


def test_database_error_caused_by_the_event_is_dead_lettered():
    # 23505 unique violation: the database is fine, the event is not, so it is not an outage.
    consumer = FakeConsumer([FakeMessage(encode(envelope()))])
    sink, sleep = FakeSink(), FakeSleep()

    async def handler(event):
        raise driver_error(DriverError("23505"))

    run(consumer, handler, sink, sleep)

    assert sleep.waits == [0.5, 1.0]
    assert len(sink.records) == 1
    assert "DBAPIError" in sink.records[0][2]
    assert consumer.commits == [{(TOPIC, 0): 1}]


def test_file_error_in_handler_is_not_an_outage():
    # T-005 AC-10: only network errors stop the reader; a missing file is a bad event, retried then dead-lettered.
    consumer = FakeConsumer([FakeMessage(encode(envelope()))])
    sink, sleep = FakeSink(), FakeSleep()

    async def handler(event):
        raise FileNotFoundError("missing.json")

    run(consumer, handler, sink, sleep)

    assert sleep.waits == [0.5, 1.0]
    assert len(sink.records) == 1
    assert "FileNotFoundError" in sink.records[0][2]
    assert consumer.commits == [{(TOPIC, 0): 1}]


@pytest.mark.parametrize(
    ("error", "outage"),
    [
        (ConnectionResetError("reset"), True),
        (ConnectionRefusedError("refused"), True),
        (socket.gaierror("name not known"), True),
        (TimeoutError("timed out"), True),
        (FileNotFoundError("missing.json"), False),
        (PermissionError("denied"), False),
        (IsADirectoryError("a folder"), False),
    ],
    ids=["reset", "refused", "dns", "timeout", "file-not-found", "permission", "is-a-directory"],
)
def test_only_network_errors_are_outages(error, outage):
    assert is_outage(error) is outage


# T-006 AC-6: a TLS failure or a network that cannot be reached is an outage, not a bad event


@pytest.mark.parametrize(
    "error",
    [
        ssl.SSLError("tls handshake failed"),
        OSError(errno.ENETUNREACH, "network is unreachable"),
        OSError(errno.EHOSTUNREACH, "no route to host"),
        OSError(errno.ETIMEDOUT, "connection timed out"),
    ],
    ids=["ssl", "network-unreachable", "host-unreachable", "timed-out"],
)
def test_network_oserrors_are_outages(error):
    assert is_outage(error) is True


def test_other_oserrors_with_an_errno_are_not_outages():
    assert is_outage(OSError(errno.ENOSPC, "no space left on device")) is False


# T-005 AC-8, D-027: an error that will fail on every try is dead-lettered at once


def test_permanent_error_is_dead_lettered_without_retries():
    value = encode(envelope())
    consumer = FakeConsumer([FakeMessage(value, offset=0), FakeMessage(encode(envelope(event_id=OTHER_ID)), offset=1)])
    sink, sleep, calls = FakeSink(), FakeSleep(), []

    async def handler(event):
        calls.append(event.event_id)
        if event.event_id == EVENT_ID:
            raise PermanentError("payload has no products")

    run(consumer, handler, sink, sleep)

    assert calls == [EVENT_ID, OTHER_ID]
    assert sleep.waits == []
    assert [(p, v) for p, v, _ in sink.records] == [(Position(TOPIC, 0, 0), value)]
    assert "payload has no products" in sink.records[0][2]
    assert "PermanentError" in sink.records[0][2]
    assert "3 tries" not in sink.records[0][2]
    assert consumer.commits == [{(TOPIC, 0): 1}, {(TOPIC, 0): 2}]


def test_permanent_error_subclass_skips_retries_too():
    class BadPayload(PermanentError):
        pass

    consumer = FakeConsumer([FakeMessage(encode(envelope()))])
    sink, sleep = FakeSink(), FakeSleep()

    async def handler(event):
        raise BadPayload("wrong type")

    run(consumer, handler, sink, sleep)

    assert sleep.waits == []
    assert "BadPayload" in sink.records[0][2]


# T-005 AC-10, D-029: each handler try has a time limit; a timeout stops the reader like an outage


def test_handler_time_limit_is_30_seconds():
    assert HANDLER_TIMEOUT == 30.0


def test_hanging_handler_stops_the_reader_without_dead_letter():
    consumer = FakeConsumer([FakeMessage(encode(envelope())), FakeMessage(encode(envelope(event_id=OTHER_ID)))])
    sink, sleep, calls = FakeSink(), FakeSleep(), []

    async def hanging(event):
        calls.append(event.event_id)
        await asyncio.sleep(10)

    source = KafkaEventSource(consumer, dead_letters=sink, sleep=sleep, handler_timeout=0.05)
    with pytest.raises(TimeoutError):
        asyncio.run(source.consume(hanging))

    assert calls == [EVENT_ID]
    assert sleep.waits == []
    assert sink.records == []
    assert consumer.commits == []
    assert consumer.calls == ["start", "stop"]


def test_hanging_handler_stops_the_reader_without_a_sink():
    consumer = FakeConsumer([FakeMessage(encode(envelope()))])

    async def hanging(event):
        await asyncio.sleep(10)

    with pytest.raises(TimeoutError):
        asyncio.run(KafkaEventSource(consumer, handler_timeout=0.05).consume(hanging))
    assert consumer.commits == []


def test_handler_within_the_time_limit_is_handled():
    consumer = FakeConsumer([FakeMessage(encode(envelope()))])
    sink, seen = FakeSink(), []

    async def quick(event):
        await asyncio.sleep(0)
        seen.append(event.event_id)

    source = KafkaEventSource(consumer, dead_letters=sink, sleep=FakeSleep(), handler_timeout=5)
    asyncio.run(source.consume(quick))

    assert seen == [EVENT_ID]
    assert sink.records == []
    assert consumer.commits == [{(TOPIC, 0): 1}]


def test_failed_dead_letter_write_stops_without_commit():
    log = []
    consumer = LoggingConsumer([FakeMessage(b"garbage"), FakeMessage(encode(envelope()))], log)
    seen = []

    with pytest.raises(RuntimeError, match="dead_letters write failed"):
        run(consumer, recording_handler(seen), FakeSink(log, fail=True))

    assert log == ["dead letter failed"]
    assert seen == []
    assert consumer.commits == []


# The dead_letters table itself, on the local test database


@pytest.fixture
def db_url():
    url = database_url_or_skip()
    command.upgrade(alembic_config(url), "head")

    async def reset():
        engine = create_async_engine(url)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("CREATE TABLE IF NOT EXISTS test_writes (event_id text NOT NULL)"))
                await conn.execute(text("DELETE FROM test_writes"))
                await conn.execute(processed_events.delete())
                await conn.execute(dead_letters.delete())
        finally:
            await engine.dispose()

    asyncio.run(reset())
    return url


def run_with_engine(url, body):
    async def main():
        engine = create_async_engine(url)
        try:
            return await body(engine)
        finally:
            await engine.dispose()

    return asyncio.run(main())


async def dead_letter_rows(engine):
    async with engine.connect() as conn:
        rows = await conn.execute(
            select(
                dead_letters.c.topic,
                dead_letters.c.partition,
                dead_letters.c.offset,
                dead_letters.c.payload,
                dead_letters.c.error,
                dead_letters.c.created_at,
            ).order_by(dead_letters.c.id)
        )
        return [tuple(r) for r in rows]


def test_postgres_sink_writes_one_row(db_url):
    async def body(engine):
        sink = PostgresDeadLetterSink(engine)
        await sink.record(Position("test.topic", 2, 7), b"\xff not utf-8", "broken")
        await sink.record(Position("test.topic", 2, 8), None, "no value")
        return await dead_letter_rows(engine)

    rows = run_with_engine(db_url, body)
    assert [r[:5] for r in rows] == [
        ("test.topic", 2, 7, b"\xff not utf-8", "broken"),
        ("test.topic", 2, 8, None, "no value"),
    ]
    assert all(r[5].tzinfo is not None for r in rows)


def test_postgres_sink_keeps_one_row_per_position(db_url):
    # D-022: the same message delivered again keeps the first row and raises nothing.
    async def body(engine):
        sink = PostgresDeadLetterSink(engine)
        await sink.record(Position("test.topic", 0, 1), b"first", "first error")
        await sink.record(Position("test.topic", 0, 1), b"again", "second error")
        return await dead_letter_rows(engine)

    rows = run_with_engine(db_url, body)
    assert [r[:5] for r in rows] == [("test.topic", 0, 1, b"first", "first error")]


def test_handler_retried_after_one_failure_saves_the_event_once(db_url):
    # AC-4 on the real tables: the failed try saves nothing, the retry saves the write and its record once.
    tries = []

    async def flaky(event, conn):
        tries.append(event.event_id)
        await conn.execute(text("INSERT INTO test_writes (event_id) VALUES (:id)"), {"id": event.event_id})
        if len(tries) == 1:
            raise RuntimeError("first try broke")

    consumer = FakeConsumer([FakeMessage(encode(envelope()), offset=6)])

    async def body(engine):
        source = KafkaEventSource(consumer, dead_letters=PostgresDeadLetterSink(engine), sleep=FakeSleep())
        await source.consume(idempotent(engine, flaky))
        async with engine.connect() as conn:
            writes = (await conn.execute(text("SELECT event_id FROM test_writes"))).scalars().all()
            processed = (await conn.execute(select(processed_events.c.event_id))).scalars().all()
        return list(writes), list(processed), await dead_letter_rows(engine)

    writes, processed, rows = run_with_engine(db_url, body)
    assert tries == [EVENT_ID, EVENT_ID]
    assert writes == [EVENT_ID]
    assert processed == [EVENT_ID]
    assert rows == []
    assert consumer.commits == [{(TOPIC, 0): 7}]


def test_failing_handler_end_to_end(db_url):
    # AC-5 on the real tables: one dead_letters row, no processed_events row, the next event is saved.
    async def failing(event, conn):
        await conn.execute(text("INSERT INTO test_writes (event_id) VALUES (:id)"), {"id": event.event_id})
        if event.event_id == EVENT_ID:
            raise RuntimeError("handler broke")

    value = encode(envelope())
    consumer = FakeConsumer([FakeMessage(value, offset=0), FakeMessage(encode(envelope(event_id=OTHER_ID)), offset=1)])

    async def body(engine):
        source = KafkaEventSource(consumer, dead_letters=PostgresDeadLetterSink(engine), sleep=FakeSleep())
        await source.consume(idempotent(engine, failing))
        async with engine.connect() as conn:
            writes = (await conn.execute(text("SELECT event_id FROM test_writes"))).scalars().all()
            processed = (await conn.execute(select(processed_events.c.event_id))).scalars().all()
        return list(writes), list(processed), await dead_letter_rows(engine)

    writes, processed, rows = run_with_engine(db_url, body)
    assert writes == [OTHER_ID]
    assert processed == [OTHER_ID]
    assert [r[:4] for r in rows] == [(TOPIC, 0, 0, value)]
    assert "handler broke" in rows[0][4]
    assert consumer.commits == [{(TOPIC, 0): 1}, {(TOPIC, 0): 2}]
