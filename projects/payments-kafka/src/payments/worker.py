"""Kafka consumer loop for one service, with delayed retries, a DLQ and DLQ replay.

For each message, in order:

1. **Poison?** Not JSON, or missing the fields its topic requires → straight to the DLQ.
   Retrying cannot fix it, and it must not block the partition.
2. **Handle** it in the service's own database transaction (inbox included).
3. **Transient error** (anything else raised: database down, a bug) → the next retry topic,
   or the DLQ after the last one. The headers keep the error and where the message came
   from, so the DLQ can be read and replayed.
4. **Commit the offset** only after 2 succeeded or 3 was acknowledged by the brokers. A
   crash in between means a redelivery, which the inbox makes harmless. So does a commit
   refused because a rebalance moved the partition meanwhile: the worker carries on, and
   the partition's new owner gets the message again.

**Provider down** (the service's circuit breaker is open, `breaker.py`): the message is
neither retried nor dead-lettered. The worker rewinds to it and pauses its partitions
until the breaker allows a probe; it keeps polling meanwhile, so it stays in its group.
The backlog waits in the topic and drains when the provider is back.

A retry level is a separate consumer that waits until the message is old enough
(`RETRY_DELAYS`) before handling it, so the main topic never stalls behind a retry.
Retries break per-key ordering on purpose: the saga sends one command per order at a
time and its state machine ignores late or repeated replies.
"""

import json
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition
from psycopg import Connection

from payments import topics
from payments.breaker import CircuitOpen
from payments.metrics import COMMITS_LOST, HANDLE_SECONDS, MESSAGES, REBALANCES

Handler = Callable[[Connection, dict], None]
COMMAND_FIELDS = ("command_id", "idempotency_key", "order_id", "action", "order")
REPLY_FIELDS = ("order_id", "command_id", "outcome", "reason", "data")
TRACE_LIMIT = 2000  # bytes of stack trace kept in a DLQ header
MOVED = {  # commit refused because the group rebalanced while the message was handled
    KafkaError.ILLEGAL_GENERATION, KafkaError.REBALANCE_IN_PROGRESS,
    KafkaError.UNKNOWN_MEMBER_ID, KafkaError._ASSIGNMENT_LOST, KafkaError.STALE_MEMBER_EPOCH,
}  # fmt: skip


class PoisonMessage(ValueError):
    """The message can never be processed as it is."""


class WorkerKilled(Exception):
    """The demo's "kill a consumer" button: the worker dies after handling a message and
    before committing its offset, so the message is delivered again to its replacement."""


def parse(topic: str, value: bytes | None) -> dict:
    try:
        payload = json.loads(value or b"")
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PoisonMessage(f"not JSON: {error}") from error
    if not isinstance(payload, dict):
        raise PoisonMessage("not a JSON object")
    required = REPLY_FIELDS if topic.endswith("saga.replies") else COMMAND_FIELDS
    missing = [name for name in required if name not in payload]
    if missing:
        raise PoisonMessage(f"missing {', '.join(missing)}")
    return payload


def consumer(bootstrap: str, group: str, **extra) -> Consumer:
    return Consumer({
        "bootstrap.servers": bootstrap,
        "group.id": group,
        "enable.auto.commit": False,  # commit only after the work is done
        "auto.offset.reset": "earliest",
        "partition.assignment.strategy": "cooperative-sticky",
        "max.poll.interval.ms": 300_000,  # above the longest retry delay
        "queued.max.messages.kbytes": 8192,  # prefetch per consumer: up to 48 share a machine
        **extra,
    })  # fmt: skip


@dataclass
class Stats:
    handled: int = 0
    retried: int = 0
    dead: int = 0
    paused: int = 0  # times the worker paused for an open circuit
    uncommitted: int = 0  # handled, but the partition moved before the commit
    errors: list[str] = field(default_factory=list)


@dataclass
class Worker:
    """Consumes one topic of a family: the main topic (level 0) or one retry level."""

    name: str
    topic: str  # the base topic, without prefix
    handler: Handler
    conn: Connection
    kafka: Consumer
    producer: Producer
    level: int = 0
    prefix: str = ""
    delays: tuple[float, ...] = topics.RETRY_DELAYS
    stats: Stats = field(default_factory=Stats)
    resume_at: float | None = None  # monotonic time; set while paused
    client_id: str = ""  # how the brokers and the dashboard name this consumer
    assigned: set[int] = field(default_factory=set)  # partitions it owns now
    kill_pending: bool = False
    recreate: bool = False  # set by the runtime's watchdog: leave, close, let it start anew
    on_rebalance: Callable[["Worker", str, list[int]], None] | None = None

    @property
    def source(self) -> str:
        base = self.topic if self.level == 0 else topics.retry_topic(self.topic, self.level)
        return self.prefix + base

    def run(self, stop: threading.Event, poll: float = 0.2) -> None:
        level = str(self.level)

        def changed(change: str):
            def callback(_consumer, partitions) -> None:
                numbers = sorted(p.partition for p in partitions)
                if change == "assigned":
                    self.assigned |= set(numbers)
                else:
                    self.assigned -= set(numbers)
                REBALANCES.labels(self.name, level, change).inc(len(partitions))
                if self.on_rebalance and numbers:
                    self.on_rebalance(self, change, numbers)

            return callback

        self.kafka.subscribe([self.source], on_assign=changed("assigned"),
                             on_revoke=changed("revoked"), on_lost=changed("revoked"))  # fmt: skip
        try:
            while not stop.is_set() and not self.recreate:
                self._pause_or_resume()
                message = self.kafka.poll(poll)
                if message is None:
                    continue
                if message.error():
                    if message.error().code() != KafkaError._PARTITION_EOF:
                        self.stats.errors.append(str(message.error()))
                    continue
                if self.resume_at is not None:
                    self._rewind(message)  # fetched before the pause: it comes back later
                    continue
                if not self._wait_for_delay(message, stop):
                    return  # stopping: the offset stays uncommitted, the message comes back
                outcome = self.process(message)
                if self.kill_pending:
                    raise WorkerKilled(f"{self.client_id} killed before committing")
                if outcome != "paused":
                    self._commit(message)
        finally:
            self.assigned.clear()
            self.kafka.unsubscribe()
            self.kafka.close()

    def process(self, message: Message) -> str:
        """Handle one message; return "handled", "retried", "dead" or "paused" (not done:
        the offset must not be committed)."""
        started = time.monotonic()
        outcome = self._process(message)
        MESSAGES.labels(self.name, str(self.level), outcome).inc()
        if outcome == "handled":
            HANDLE_SECONDS.labels(self.name).observe(time.monotonic() - started)
        return outcome

    def _process(self, message: Message) -> str:
        try:
            payload = parse(self.topic, message.value())
        except PoisonMessage as poison:
            self._forward(message, topics.dlq_topic(self.topic), poison)
            self.stats.dead += 1
            return "dead"
        try:
            self.handler(self.conn, payload)
        except CircuitOpen as circuit:  # the provider is down: wait, do not burn retries
            self.resume_at = circuit.retry_at
            self.kafka.pause(self.kafka.assignment())
            self._rewind(message)
            self.stats.paused += 1
            return "paused"
        except Exception as error:  # transient until proven otherwise: retry, then DLQ
            if self.conn.closed or self.conn.broken:
                raise  # the connection is gone: let the supervisor restart the worker
            if self.level < len(self.delays):
                self._forward(message, topics.retry_topic(self.topic, self.level + 1), error)
                self.stats.retried += 1
                return "retried"
            self._forward(message, topics.dlq_topic(self.topic), error)
            self.stats.dead += 1
            return "dead"
        self.stats.handled += 1
        return "handled"

    def _commit(self, message: Message) -> None:
        try:
            self.kafka.commit(message=message, asynchronous=False)
        except KafkaException as error:
            if error.args[0].code() not in MOVED:
                raise
            self.stats.uncommitted += 1
            COMMITS_LOST.labels(self.name).inc()

    def _pause_or_resume(self) -> None:
        if self.resume_at is None:
            return
        assigned = self.kafka.assignment()
        if time.monotonic() >= self.resume_at:
            self.resume_at = None
            self.kafka.resume(assigned)  # the next message is the breaker's probe
        else:
            self.kafka.pause(assigned)  # including partitions assigned during the pause

    def _rewind(self, message: Message) -> None:
        self.kafka.seek(TopicPartition(message.topic(), message.partition(), message.offset()))

    def _wait_for_delay(self, message: Message, stop: threading.Event) -> bool:
        if self.level == 0:
            return True
        _, created_ms = message.timestamp()
        due = created_ms / 1000 + self.delays[self.level - 1]
        while (left := due - time.time()) > 0:
            if stop.wait(min(left, 0.5)):
                return False
        return True

    def _forward(self, message: Message, target: str, error: BaseException) -> None:
        """Copy the message to a retry topic or the DLQ, with the reason in its headers,
        and wait for the brokers to acknowledge it before the caller commits the offset."""
        original = dict(message.headers() or [])
        headers = {
            **{k: v for k, v in original.items() if not k.startswith("x-")},
            "x-error": f"{type(error).__name__}: {error}"[:500],
            "x-trace": "".join(traceback.format_exception(error))[-TRACE_LIMIT:],
            "x-original-topic": original.get("x-original-topic") or self.topic.encode(),
            "x-original-partition": str(message.partition()),
            "x-original-offset": str(message.offset()),
            "x-attempt": str(self.level + 1),
            "x-failed-by": self.name,
        }
        failures: list[KafkaError] = []
        self.producer.produce(
            self.prefix + target, key=message.key(), value=message.value(), headers=headers,
            on_delivery=lambda err, _msg: failures.append(err) if err else None,
        )  # fmt: skip
        if self.producer.flush(15) > 0 or failures:
            raise RuntimeError(f"could not move the message to {target}: {failures}")


def make_worker(name: str, topic: str, handler: Handler, connect: Callable[[], Connection],
                bootstrap: str, producer: Producer, level: int = 0, prefix: str = "",
                delays: tuple[float, ...] = topics.RETRY_DELAYS,
                **consumer_extra) -> Worker:  # fmt: skip
    """A worker with its own consumer (group per topic and level) and database connection."""
    group = f"{prefix}{name}" + (f".retry.{level}" if level else "")
    client = f"{name}.{level}.{uuid.uuid4().hex[:4]}"  # a restarted worker shows as a new owner
    kafka = consumer(bootstrap, group, **{"client.id": client, **consumer_extra})
    return Worker(name, topic, handler, connect(), kafka, producer, level=level, prefix=prefix,
                  delays=delays, client_id=client)  # fmt: skip


def workers_for(name: str, topic: str, handler: Handler, connect: Callable[[], Connection],
                bootstrap: str, producer: Producer, prefix: str = "",
                delays: tuple[float, ...] = topics.RETRY_DELAYS,
                **consumer_extra) -> list[Worker]:  # fmt: skip
    """One worker for the main topic and one per retry level."""
    return [make_worker(name, topic, handler, connect, bootstrap, producer, level, prefix,
                        delays, **consumer_extra)
            for level in range(len(delays) + 1)]  # fmt: skip


def replay_dlq(bootstrap: str, topic: str, producer: Producer, prefix: str = "",
               limit: int = 1000, idle: float = 3.0) -> int:  # fmt: skip
    """Send what is in `topic`'s DLQ back to `topic`, once the cause is fixed. Returns how many
    messages were replayed. The consumer group remembers its place, so a message is replayed
    once; a message that fails again simply lands in the DLQ again."""
    dlq = prefix + topics.dlq_topic(topic)
    reader = consumer(bootstrap, f"{dlq}.replay")
    reader.subscribe([dlq])
    replayed, quiet_since = 0, time.monotonic()
    try:
        while replayed < limit and time.monotonic() - quiet_since < idle:
            message = reader.poll(0.5)
            if message is None or message.error():
                continue
            quiet_since = time.monotonic()
            headers = {k: v for k, v in (message.headers() or []) if not k.startswith("x-")}
            headers["x-replayed-from"] = dlq
            producer.produce(prefix + topic, key=message.key(), value=message.value(),
                             headers=headers)  # fmt: skip
            if producer.flush(15) > 0:
                raise RuntimeError("replay not acknowledged")
            reader.commit(message=message, asynchronous=False)
            replayed += 1
    finally:
        reader.close()
    return replayed
