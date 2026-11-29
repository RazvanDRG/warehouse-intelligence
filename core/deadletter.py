"""Messages that cannot be handled are kept in dead_letters with their error, so nothing is lost silently.

An event source uses this in two places (D-018 to D-022):
- a message it cannot read goes straight to the sink;
- a handler that fails is tried again after each wait in RETRY_DELAYS; after the last try the message
  goes to the sink. An error that means the database cannot be reached is raised at once instead: during
  an outage every event would fail, so the source stops and the events wait in the source (D-020).
- a PermanentError (an event that fails the same way on every try) goes to the sink at once (D-027);
- each try runs with a time limit; a timeout is treated as an outage and stops the source (D-029).
The source saves its read position only after the sink returns; if the sink fails, the source stops.
"""

import asyncio
import errno
import socket
import ssl
from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine

from core.db.tables import dead_letters
from core.events import Event, EventHandler, Position

# Waits between tries of a failing handler: 3 tries in all (D-019).
RETRY_DELAYS: tuple[float, ...] = (0.5, 1.0)

# The time limit of one handler try, in seconds (D-029).
HANDLER_TIMEOUT: float = 30.0

# Errors that mean the database cannot be reached: ConnectionError a refused or reset connection,
# socket.gaierror a host name that does not resolve, TimeoutError a connection or a handler try that
# ran out of time (D-029), PoolTimeoutError a pool with no free connection, ssl.SSLError a TLS failure on
# the way to the database. Other OSErrors (a missing file, a permission) come from the event, not the
# network, so they are retried and dead-lettered; OUTAGE_ERRNOS lists the network ones.
OUTAGE_ERRORS: tuple[type[BaseException], ...] = (
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
    ConnectionError,
    socket.gaierror,
    TimeoutError,
    ssl.SSLError,
)

# OSError codes that mean the network or the host cannot be reached. Windows sockets report their own
# WSAE codes, so those count too where the platform has them.
OUTAGE_ERRNOS: frozenset[int] = frozenset(
    code
    for name in ("ENETUNREACH", "EHOSTUNREACH", "ETIMEDOUT", "WSAENETUNREACH", "WSAEHOSTUNREACH", "WSAETIMEDOUT")
    if (code := getattr(errno, name, None)) is not None
)

# Postgres error classes (the first two characters of SQLSTATE) that mean the server is unreachable or
# unwell, not that the event is bad: 08 connection exception, 53 insufficient resources (for example
# too many connections), 57 operator intervention (for example a shutdown or a server still starting).
# Some drivers report these as a plain DBAPIError, so the class is checked as well as the type.
OUTAGE_SQLSTATE_CLASSES: tuple[str, ...] = ("08", "53", "57")

Sleep = Callable[[float], Awaitable[None]]


class PermanentError(Exception):
    """An event that fails the same way on every try (for example a broken payload): no retries (D-027)."""


@runtime_checkable
class DeadLetterSink(Protocol):
    async def record(self, position: Position, payload: bytes | None, error: str) -> None:
        """Keep the message at position with its raw bytes (None when it had no value) and the error."""
        ...


class PostgresDeadLetterSink:
    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def record(self, position: Position, payload: bytes | None, error: str) -> None:
        statement = (
            insert(dead_letters)
            .values(
                topic=position.topic,
                partition=position.partition,
                offset=position.offset,
                payload=payload,
                error=error,
            )
            # The same message delivered again keeps the first row (D-022).
            .on_conflict_do_nothing(
                index_elements=[dead_letters.c.topic, dead_letters.c.partition, dead_letters.c.offset]
            )
        )
        async with self._engine.begin() as conn:
            await conn.execute(statement)


def _sqlstate(error: DBAPIError) -> str:
    # The driver's error, or the native error it wraps, carries the code.
    for source in (error.orig, getattr(error.orig, "__cause__", None)):
        code = getattr(source, "sqlstate", None) or getattr(source, "pgcode", None)
        if isinstance(code, str):
            return code
    return ""


def is_outage(error: BaseException) -> bool:
    if isinstance(error, OUTAGE_ERRORS):
        return True
    if isinstance(error, OSError) and error.errno in OUTAGE_ERRNOS:
        return True
    if isinstance(error, DBAPIError):
        return error.connection_invalidated or _sqlstate(error)[:2] in OUTAGE_SQLSTATE_CLASSES
    return False


async def run_with_time_limit(handler: EventHandler, event: Event, timeout: float = HANDLER_TIMEOUT) -> None:
    """One handler try; raises TimeoutError when it takes longer than timeout seconds."""
    await asyncio.wait_for(handler(event), timeout)


async def run_with_retries(
    handler: EventHandler, event: Event, sleep: Sleep, timeout: float = HANDLER_TIMEOUT
) -> Exception | None:
    """Run handler, trying again after each wait in RETRY_DELAYS.

    Returns None when a try succeeds, or the last error when every try failed. A PermanentError is
    returned after the first try. An outage error, a timeout included, is raised at once.
    """
    for delay in (*RETRY_DELAYS, None):
        try:
            await run_with_time_limit(handler, event, timeout)
            return None
        except Exception as error:
            if is_outage(error):
                raise
            if delay is None or isinstance(error, PermanentError):
                return error
            await sleep(delay)
    raise AssertionError("unreachable")


def handler_error_text(error: Exception) -> str:
    if isinstance(error, PermanentError):
        return f"handler refused the event: {type(error).__name__}: {error}"
    return f"handler failed after {len(RETRY_DELAYS) + 1} tries: {type(error).__name__}: {error}"
