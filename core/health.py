"""Readiness checks: each check is an async callable that returns on success and raises when its dependency is down.

Ingest status is reported next to them but never decides readiness (D-035): the API still serves the data it
has when the event feed is down or behind.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

Check = Callable[[], Awaitable[None]]


def postgres_check(engine: AsyncEngine) -> Check:
    async def check() -> None:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    return check


def redis_check(client: Redis) -> Check:
    async def check() -> None:
        await client.ping()

    return check


async def run_checks(checks: dict[str, Check], timeout: float) -> dict[str, str]:
    """Run every check concurrently; a check that raises or exceeds the timeout is "down"."""

    async def one(check: Check) -> str:
        try:
            await asyncio.wait_for(check(), timeout)
        except Exception:
            # The error text can hold hosts or credentials, so it never leaves this function.
            return "down"
        return "ok"

    results = await asyncio.gather(*(one(c) for c in checks.values()))
    return dict(zip(checks, results, strict=True))


@dataclass(frozen=True)
class PartitionLag:
    """How many messages of one topic partition the reader has not handled yet."""

    topic: str
    partition: int
    lag: int


# Reads the lag of every partition the reader follows; raises when the event feed cannot be reached.
LagProbe = Callable[[], Awaitable[list[PartitionLag]]]

IngestState = Literal["ok", "lagging", "down", "not_configured"]


@dataclass(frozen=True)
class IngestStatus:
    status: IngestState
    # The total over every partition; None when it could not be read.
    lag: int | None
    partitions: tuple[PartitionLag, ...] = ()

    def summary(self) -> dict[str, object]:
        return {"status": self.status, "lag": self.lag}


async def ingest_status(probe: LagProbe | None, threshold: int, timeout: float) -> IngestStatus:
    """The reader's status: lagging above threshold messages, down when the probe raises or times out."""
    if probe is None:
        return IngestStatus("not_configured", None)
    try:
        partitions = await asyncio.wait_for(probe(), timeout)
    except Exception:
        # Same rule as run_checks: the error text can hold hosts or credentials.
        return IngestStatus("down", None)
    total = sum(p.lag for p in partitions)
    return IngestStatus("lagging" if total > threshold else "ok", total, tuple(partitions))
