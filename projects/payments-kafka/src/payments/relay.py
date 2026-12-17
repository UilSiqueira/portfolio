"""Outbox relay: publish the outbox to Kafka, then mark the rows sent.

A batch is marked sent only after every message in it is acknowledged by the brokers
(`acks=all`, so by at least `min.insync.replicas` of them). If one fails, the transaction
rolls back and the whole batch goes again: duplicates are possible, loss is not, and the
consumers' inbox drops the duplicates.
"""

import json
import logging
import threading

from confluent_kafka import KafkaError, Message, Producer
from psycopg import Connection

from payments import store
from payments.metrics import RELAY_FAILURES, RELAY_PUBLISHED
from payments.store import OutboxMessage


class PublishFailed(Exception):
    pass


def producer(bootstrap: str, **extra) -> Producer:
    return Producer({
        "bootstrap.servers": bootstrap,
        "enable.idempotence": True,  # no duplicates from the producer's own retries
        "acks": "all",
        "linger.ms": 5,
        "compression.type": "lz4",
        **extra,
    })  # fmt: skip


class KafkaPublisher:
    def __init__(self, kafka: Producer, prefix: str = "", timeout: float = 15.0) -> None:
        self.kafka, self.prefix, self.timeout = kafka, prefix, timeout

    def publish_batch(self, conn: Connection, limit: int = 500) -> int:
        """One relay round: send up to `limit` rows and wait for every acknowledgement."""
        errors: list[KafkaError] = []

        def delivered(error: KafkaError | None, message: Message) -> None:
            if error is not None:
                errors.append(error)

        def send(row: OutboxMessage) -> None:
            self.kafka.produce(
                self.prefix + row.topic,
                key=row.key.encode(),
                value=json.dumps(row.payload).encode(),
                headers={"message-id": row.message_id},
                on_delivery=delivered,
            )

        def send_all(rows: list[OutboxMessage]) -> None:
            for row in rows:
                send(row)
            if self.kafka.flush(self.timeout) > 0:
                raise PublishFailed("timed out waiting for acknowledgements")
            if errors:
                raise PublishFailed(str(errors[0]))

        return store.relay_batch(conn, send_all, limit)


def run(conn: Connection, publisher: KafkaPublisher, stop: threading.Event,
        idle_wait: float = 0.05) -> None:  # fmt: skip
    """Relay until `stop` is set. Polling keeps it simple; LISTEN/NOTIFY would cut latency.
    A failed batch stays in the outbox (its transaction rolled back) and is tried again."""
    while not stop.is_set():
        try:
            published = publisher.publish_batch(conn)
        except PublishFailed as error:
            RELAY_FAILURES.inc()
            logging.getLogger(__name__).warning("relay: %s; retrying", error)
            stop.wait(1.0)
            continue
        RELAY_PUBLISHED.inc(published)
        if published == 0:
            stop.wait(idle_wait)
