"""Handle each event once, even when the source delivers it again (D-015).

Delivery is at-least-once: a commit lost to a rebalance, or a new consumer group that starts from the
earliest kept message, delivers events that were already handled. The wrapper records each event_id in
processed_events in the same transaction as the handler's writes, so both are saved or neither is.
The source commits its offset only after the wrapper returns, that is after the transaction commits.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from core.db.tables import processed_events
from core.events import Event, EventHandler, Position

logger = logging.getLogger(__name__)


class Writer:
    """What a handler gets: it runs statements inside the wrapper's transaction and nothing else.

    It has no commit, rollback or begin, so a handler cannot save its writes without the
    processed_events row, or the other way round (T-005).
    """

    __slots__ = ("_conn",)

    def __init__(self, conn: AsyncConnection):
        self._conn = conn

    async def execute(self, statement: Any, parameters: Any = None) -> Result:
        if parameters is None:
            return await self._conn.execute(statement)
        return await self._conn.execute(statement, parameters)


# A handler that writes through the writer it is given, inside the wrapper's transaction.
TransactionalHandler = Callable[[Event, Writer], Awaitable[None]]


def _where(position: Position) -> str:
    return f"{position.topic}/{position.partition}/{position.offset}"


async def _log_skip(conn: AsyncConnection, event: Event) -> None:
    stored = (
        await conn.execute(
            select(processed_events.c.topic, processed_events.c.partition, processed_events.c.offset).where(
                processed_events.c.event_id == event.event_id
            )
        )
    ).first()
    first = _where(Position(*stored)) if stored is not None else "unknown"
    # Shows a wrong upstream event_id: two different messages that share one id.
    logger.debug(
        "skipped event %s: already handled at %s, delivered again at %s",
        event.event_id,
        first,
        _where(event.position),
    )


def idempotent(engine: AsyncEngine, handler: TransactionalHandler) -> EventHandler:
    async def handle(event: Event) -> None:
        if event.position is None:
            raise ValueError(f"event {event.event_id} has no position; the event source must set it")
        async with engine.begin() as conn:
            statement = (
                insert(processed_events)
                .values(
                    event_id=event.event_id,
                    topic=event.position.topic,
                    partition=event.position.partition,
                    offset=event.position.offset,
                )
                .on_conflict_do_nothing(index_elements=[processed_events.c.event_id])
                .returning(processed_events.c.event_id)
            )
            if (await conn.execute(statement)).first() is None:
                # Already handled: skip it; the transaction commits and the source moves on.
                if logger.isEnabledFor(logging.DEBUG):
                    await _log_skip(conn, event)
                return
            await handler(event, Writer(conn))

    return handle
