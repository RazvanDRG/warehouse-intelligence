"""Kafka test access: a local broker only, from TEST_KAFKA_BOOTSTRAP_SERVERS (D-030).

The name has no KAFKA_ prefix, so it can never be read as the app's own Kafka settings.
"""

import asyncio
import json
import os
import time
import uuid

import pytest
from aiokafka import AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import CoordinatorLoadInProgressError, CoordinatorNotAvailableError, NotCoordinatorError
from pydantic_settings import BaseSettings, SettingsConfigDict

from adapters.warehouse.kafka_config import WAREHOUSE_TOPICS, KafkaSettings
from tests.dbsupport import ROOT

# localhost for a developer machine or CI, kafka for the compose service.
LOCAL_BROKER_HOSTS = {"localhost", "127.0.0.1", "kafka"}


class _TestKafkaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    test_kafka_bootstrap_servers: str = ""


def check_test_broker(servers: str) -> str:
    """Refuse any broker that is not local: the tests create topics and write messages."""
    for server in servers.split(","):
        host = server.strip().rsplit(":", 1)[0]
        if host not in LOCAL_BROKER_HOSTS:
            raise ValueError(
                f"TEST_KAFKA_BOOTSTRAP_SERVERS must point to a local broker ({sorted(LOCAL_BROKER_HOSTS)}), "
                f"not {host!r}"
            )
    return servers


def broker_or_skip() -> str:
    servers = _TestKafkaSettings().test_kafka_bootstrap_servers
    if not servers:
        if os.environ.get("CI") == "true":
            pytest.fail("TEST_KAFKA_BOOTSTRAP_SERVERS is required in CI: the Kafka tests must run there")
        pytest.skip("TEST_KAFKA_BOOTSTRAP_SERVERS not set: Kafka tests need the local broker (see .env.example)")
    return check_test_broker(servers)


class TopicSet:
    """The four System 1 topic names with a prefix of their own, so test runs never share messages."""

    def __init__(self, servers: str):
        self.servers = servers
        prefix = f"wi-test-{uuid.uuid4().hex[:12]}"
        self.names = {topic: f"{prefix}.{topic}" for topic in WAREHOUSE_TOPICS}

    def settings(self, group: str | None = None) -> KafkaSettings:
        return KafkaSettings(
            _env_file=None,
            bootstrap_servers=self.servers,
            group_id=group or f"wi-test-{uuid.uuid4().hex[:12]}",
            topics=list(self.names.values()),
        )

    async def create(self) -> None:
        admin = AIOKafkaAdminClient(bootstrap_servers=self.servers)
        await admin.start()
        try:
            await admin.create_topics(
                [NewTopic(name, num_partitions=1, replication_factor=1) for name in self.names.values()]
            )
        finally:
            await admin.close()

    async def delete(self) -> None:
        admin = AIOKafkaAdminClient(bootstrap_servers=self.servers)
        await admin.start()
        try:
            await admin.delete_topics(list(self.names.values()))
        finally:
            await admin.close()

    async def send(self, messages) -> dict[str, int]:
        """Send each (System 1 topic, raw dict or bytes) in order; returns how many went to each test topic."""
        producer = AIOKafkaProducer(bootstrap_servers=self.servers)
        await producer.start()
        sent: dict[str, int] = {}
        try:
            for topic, value in messages:
                data = value if isinstance(value, bytes) else json.dumps(value).encode()
                await producer.send_and_wait(self.names[topic], data)
                sent[self.names[topic]] = sent.get(self.names[topic], 0) + 1
        finally:
            await producer.stop()
        return sent

    async def committed(self, group: str) -> dict[str, int]:
        admin = AIOKafkaAdminClient(bootstrap_servers=self.servers)
        await admin.start()
        try:
            offsets = await admin.list_consumer_group_offsets(group)
        except (CoordinatorNotAvailableError, CoordinatorLoadInProgressError, NotCoordinatorError):
            # A new broker builds its offsets topic on first use; until then the group has saved nothing.
            return {}
        finally:
            await admin.close()
        return {tp.topic: meta.offset for tp, meta in offsets.items() if isinstance(tp, TopicPartition)}


async def run_until_committed(reader, topics: TopicSet, group: str, expected: dict[str, int], timeout=60.0):
    """Run the reader until the group has committed every expected offset, then stop it.

    The source commits only after the handler and its transaction return, so a full commit means every
    message was handled. The reader is cancelled, which stops the consumer cleanly.
    """
    task = asyncio.create_task(reader)
    deadline = time.monotonic() + timeout
    try:
        while True:
            if task.done():
                task.result()
                raise AssertionError("the reader stopped before reading every message")
            if await topics.committed(group) == expected:
                return
            if time.monotonic() > deadline:
                raise AssertionError(f"not every message was committed within {timeout}s: {expected}")
            await asyncio.sleep(0.5)
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
