"""Topic names, their retry and dead-letter companions, and their creation.

Every topic the saga uses has two delayed retry topics and a DLQ:

    saga.stock.commands → .retry.1 (5 s) → .retry.2 (1 min) → .dlq

A transient error (database down, a timeout) moves the message one level along; a poison
message (not JSON, missing fields) goes straight to the DLQ. The DLQ is replayed by hand
once the cause is fixed (`payments.worker.replay_dlq`).

The outbox stores the plain names; a `prefix` is added only at the Kafka boundary, so the
integration tests can give every test its own topics on one shared cluster.
"""

import contextlib
import time

from confluent_kafka import KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from payments import store

BASE: tuple[str, ...] = (*dict.fromkeys(store.COMMAND_TOPIC.values()), store.REPLIES)
RETRY_DELAYS: tuple[float, ...] = (5.0, 60.0)  # seconds, per retry level
PARTITIONS = 6  # the most consumers that can share one topic's work
REPLICATION = 3
MIN_INSYNC = 2
RETENTION_MS = 7 * 24 * 3600 * 1000  # a week: time to notice and replay a DLQ


def retry_topic(topic: str, level: int) -> str:
    return f"{topic}.retry.{level}"


def dlq_topic(topic: str) -> str:
    return f"{topic}.dlq"


def family(topic: str) -> list[str]:
    """A topic and its retry and DLQ topics."""
    levels = range(1, len(RETRY_DELAYS) + 1)
    return [topic, *(retry_topic(topic, n) for n in levels), dlq_topic(topic)]


def all_topics(prefix: str = "") -> list[str]:
    return [prefix + name for topic in BASE for name in family(topic)]


def ensure(admin: AdminClient, prefix: str = "", partitions: int = PARTITIONS,
           replication: int = REPLICATION) -> list[str]:  # fmt: skip
    """Create the missing topics; return the names created. Existing topics are left as they
    are (changing partitions later reshuffles keys: do it on purpose, not here)."""
    existing = set(admin.list_topics(timeout=10).topics)
    config = {"min.insync.replicas": str(min(MIN_INSYNC, replication)),
              "retention.ms": str(RETENTION_MS)}  # fmt: skip
    wanted = [NewTopic(name, partitions, replication, config=config)
              for name in all_topics(prefix) if name not in existing]  # fmt: skip
    if wanted:
        for future in admin.create_topics(wanted, operation_timeout=30).values():
            future.result()
        _wait_until_visible(admin, [topic.topic for topic in wanted], partitions)
    return [topic.topic for topic in wanted]


def _wait_until_visible(admin: AdminClient, names: list[str], partitions: int,
                        timeout: float = 30.0, confirmations: int = 3) -> None:  # fmt: skip
    """A created topic reaches each broker's metadata a moment later, and a metadata request
    goes to any broker: wait until several answers in a row show every partition with a
    leader, so no consumer or test asks for a topic a broker does not know yet."""
    deadline, seen = time.monotonic() + timeout, 0
    while seen < confirmations:
        known = admin.list_topics(timeout=10).topics
        ready = all(
            name in known and known[name].error is None
            and len(known[name].partitions) == partitions
            and all(p.leader >= 0 for p in known[name].partitions.values())
            for name in names
        )  # fmt: skip
        seen = seen + 1 if ready else 0
        if time.monotonic() > deadline:
            raise TimeoutError(f"topics not visible after {timeout}s: {names}")
        time.sleep(0.1)


def delete_prefixed(admin: AdminClient, prefix: str, timeout: float = 30.0) -> int:
    """Delete every topic and consumer group whose name starts with `prefix` (tests use one
    prefix each). Returns the number of topics deleted. Refuses an empty prefix."""
    if not prefix:
        raise ValueError("refusing to delete topics without a prefix")
    listed = admin.list_consumer_groups().result(timeout).valid
    groups = [g.group_id for g in listed if g.group_id.startswith(prefix)]
    if groups:
        for future in admin.delete_consumer_groups(groups, request_timeout=timeout).values():
            with contextlib.suppress(KafkaException):  # members left, or gone already
                future.result()
    names = [name for name in admin.list_topics(timeout=10).topics if name.startswith(prefix)]
    if names:
        for future in admin.delete_topics(names, operation_timeout=timeout).values():
            future.result()
    return len(names)
