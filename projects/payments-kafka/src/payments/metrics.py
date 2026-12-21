"""Prometheus metrics for the saga, all named `payments_*`.

Two kinds:
- **Events** (counters and histograms), updated where things happen: a message handled,
  a provider called, a saga step answered, a worker restarted.
- **State** (collectors read on scrape): sagas per status and per step in flight, the
  outbox backlog, Stripe's view against ours, the circuit breakers, and Kafka itself:
  brokers per AZ, ISR per partition, messages per topic, lag per group and partition with
  the consumer that owns it, and what waits in each DLQ.

Kafka's state comes from the Admin API, not from a separate exporter container: one
container less on the 8 GB machine, and it can name the owner of each partition, which the
dashboard shows next to the lag.

Served by `python -m payments.runtime` on :9464 (`/metrics`).
"""

import logging
import threading
import time
from collections.abc import Callable, Iterable

import psycopg
from confluent_kafka import ConsumerGroupTopicPartitions, KafkaException, TopicPartition
from confluent_kafka.admin import AdminClient, OffsetSpec
from prometheus_client import REGISTRY, Counter, Gauge, Histogram
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric

from payments import topics
from payments.saga import Status, Step, Undo

log = logging.getLogger(__name__)
FAST = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)  # seconds
SLOW = (0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300)  # seconds, order to charge or finish

MESSAGES = Counter("payments_messages", "Messages taken by the consumers, by outcome",
                   ["consumer", "level", "outcome"])  # fmt: skip
HANDLE_SECONDS = Histogram("payments_handle_seconds", "Time to handle one message",
                           ["consumer"], buckets=FAST)  # fmt: skip
REBALANCES = Counter("payments_rebalances", "Partitions assigned to or revoked from a consumer",
                     ["consumer", "level", "change"])  # fmt: skip
COMMITS_LOST = Counter("payments_commits_lost", "Offsets not committed because a rebalance "
                       "moved the partition; the new owner gets the message again",
                       ["consumer"])  # fmt: skip
RESTARTS = Counter("payments_worker_restarts", "Threads restarted by the supervisor", ["slot"])
RECREATED = Counter("payments_consumers_recreated", "Consumer groups that owned no partition "
                    "for too long, so the watchdog replaced their consumers",
                    ["consumer", "level"])  # fmt: skip
PROVIDER_CALLS = Counter("payments_provider_calls", "Calls to providers, by result: ok, "
                         "refused, outage, open (not made: circuit open), error",
                         ["provider", "result"])  # fmt: skip
PROVIDER_SECONDS = Histogram("payments_provider_seconds", "Provider call latency",
                             ["provider"], buckets=FAST)  # fmt: skip
SAGA_STEPS = Counter("payments_saga_steps", "Replies the saga accepted, by step and outcome",
                     ["step", "outcome"])  # fmt: skip
SAGAS_SETTLED = Counter("payments_sagas_settled", "Sagas that reached completed, cancelled "
                        "or needs_attention", ["status"])  # fmt: skip
TIME_TO_CHARGE = Histogram("payments_time_to_charge_seconds",
                           "From the order to the captured payment", buckets=SLOW)  # fmt: skip
TIME_TO_COMPLETE = Histogram("payments_time_to_complete_seconds",
                             "From the order to the last step", buckets=SLOW)  # fmt: skip
ORDERS = Counter("payments_orders_created", "Orders accepted by the API", ["replayed"])
RELAY_PUBLISHED = Counter("payments_relay_published", "Outbox messages published to Kafka")
POOL = Gauge("payments_pool_consumers", "Consumers on each service's main topic", ["consumer"])
RELAY_FAILURES = Counter("payments_relay_failures", "Outbox batches that failed to publish")

CIRCUIT_STATE = {"closed": 0, "half_open": 1, "open": 2}
STATE_METRICS = (  # what the collectors below export (the tests check both ways)
    "payments_circuit_state",
    "payments_circuit_opened_total",
    "payments_sagas",
    "payments_sagas_in_flight",
    "payments_outbox_pending",
    "payments_outbox_oldest_seconds",
    "payments_reconciliation_mismatches",
    "payments_kafka_broker_up",
    "payments_kafka_partition_replicas",
    "payments_kafka_partition_isr",
    "payments_kafka_under_replicated_partitions",
    "payments_kafka_topic_messages_total",
    "payments_kafka_consumer_lag",
    "payments_kafka_partition_owner",
    "payments_dlq_waiting",
    "payments_kafka_scrape_ok",
    "payments_kafka_scrape_seconds",
)


class _Collector:
    """A collector that declares no names up front, so several can be registered and
    removed as runtimes start and stop (tests) without clashing."""

    def describe(self) -> Iterable[Metric]:
        return []

    def register(self) -> "_Collector":
        REGISTRY.register(self)
        return self

    def unregister(self) -> None:
        REGISTRY.unregister(self)


class CircuitCollector(_Collector):
    def __init__(self, snapshot: Callable[[], dict[str, dict]]):
        self.snapshot = snapshot

    def collect(self) -> Iterable[Metric]:
        state = GaugeMetricFamily(
            "payments_circuit_state",
            "Circuit breaker: 0 closed, 1 half-open, 2 open",
            labels=["provider"],
        )
        opened = CounterMetricFamily("payments_circuit_opened", "Times the circuit opened",
                                     labels=["provider"])  # fmt: skip
        for provider, breaker in self.snapshot().items():
            state.add_metric([provider], CIRCUIT_STATE[breaker["state"]])
            opened.add_metric([provider], breaker["opened"])
        yield state
        yield opened


class DatabaseCollector(_Collector):
    """Saga and outbox state, read from Postgres on each scrape (a few `count(*)`)."""

    def __init__(self, database: str):
        self.database, self.conn, self.lock = database, None, threading.Lock()

    def collect(self) -> Iterable[Metric]:
        with self.lock:
            try:
                rows = self._query()
            except psycopg.Error as error:
                log.warning("metrics: database unavailable: %s", error)
                self.conn = None
                return
        sagas = GaugeMetricFamily("payments_sagas", "Sagas by status", labels=["status"])
        by_status = {status.value: 0 for status in Status} | dict(rows["status"])
        for status, count in by_status.items():  # zeros too: a panel shows 0, not "no data"
            sagas.add_metric([status], count)
        steps = GaugeMetricFamily("payments_sagas_in_flight", "Sagas waiting on each step",
                                  labels=["step"])  # fmt: skip
        by_step = {action.value: 0 for action in (*Step, *Undo)} | dict(rows["step"])
        for step, count in by_step.items():
            steps.add_metric([step], count)
        yield sagas
        yield steps
        yield GaugeMetricFamily("payments_outbox_pending", "Outbox messages not yet published",
                                value=rows["outbox"][0])  # fmt: skip
        yield GaugeMetricFamily("payments_outbox_oldest_seconds",
                                "Age of the oldest unpublished outbox message",
                                value=rows["outbox"][1])  # fmt: skip
        yield GaugeMetricFamily("payments_reconciliation_mismatches",
                                "Payments whose final status at Stripe differs from ours",
                                value=rows["mismatches"])  # fmt: skip

    def _query(self) -> dict:
        if self.conn is None or self.conn.closed:
            self.conn = psycopg.connect(self.database, autocommit=True)
        run = self.conn.execute
        return {
            "status": run("select state->>'status', count(*) from sagas group by 1").fetchall(),
            "step": run("select state->>'in_flight', count(*) from sagas"
                        " where state->>'in_flight' is not null group by 1").fetchall(),
            "outbox": run("select count(*), coalesce(extract(epoch from now() - min(created_at)),"
                          " 0) from outbox where published_at is null").fetchone(),
            "mismatches": run("select count(*) from payments p join stripe_intents s"
                              " using (intent_id) where s.status_rank = 5"
                              " and p.status <> s.status").fetchone()[0],
        }  # fmt: skip


class KafkaCollector(_Collector):
    """Kafka's state through the Admin API, refreshed every `interval` seconds by a thread
    (so a slow broker never makes a scrape time out). Topic and group labels drop the
    prefix, so tests and production share one dashboard."""

    def __init__(self, bootstrap: str, prefix: str = "", interval: float = 5.0):
        self.admin = AdminClient({"bootstrap.servers": bootstrap})
        self.prefix, self.interval = prefix, interval
        self.metrics: list[Metric] = []
        self.brokers_seen: dict[str, str] = {}  # broker id -> rack, to report a lost one as 0
        self.ok = True
        self.refreshed_at = time.monotonic()
        self.groups: list[str] = []  # the consumer groups last listed
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> "KafkaCollector":
        self.refresh()
        self.thread = threading.Thread(target=self._loop, name="kafka-metrics", daemon=True)
        self.thread.start()
        return self.register()

    def close(self) -> None:
        self.stop.set()
        self.unregister()

    def collect(self) -> Iterable[Metric]:
        # A read stuck on a silent broker must not pass old numbers off as new: a flat
        # line looks like a stalled system. Past a few refreshes, report nothing (a gap).
        if time.monotonic() - self.refreshed_at > max(3 * self.interval, 6.0):
            help_text = "1 if the last read of Kafka's state worked"
            return [GaugeMetricFamily("payments_kafka_scrape_ok", help_text, value=0)]
        return list(self.metrics)

    def _loop(self) -> None:
        while not self.stop.wait(self.interval):
            self.refresh()

    def refresh(self) -> None:
        started = time.monotonic()
        try:
            found = self._read()
            ok = 1
        except Exception as error:  # a broker down must not stop the other metrics
            first = self.ok  # the traceback once, when it starts failing
            log.warning("metrics: kafka unavailable: %r", error, exc_info=first)
            found, ok = [], 0
        self.ok = bool(ok)
        found.append(
            GaugeMetricFamily(
                "payments_kafka_scrape_ok", "1 if the last read of Kafka's state worked", value=ok
            )
        )
        found.append(GaugeMetricFamily("payments_kafka_scrape_seconds",
                                       "Time to read Kafka's state",
                                       value=time.monotonic() - started))  # fmt: skip
        self.metrics = found
        self.refreshed_at = time.monotonic()

    def _name(self, topic: str) -> str:
        return topic[len(self.prefix) :] if topic.startswith(self.prefix) else topic

    def _read(self) -> list[Metric]:
        admin, prefix = self.admin, self.prefix
        # A broker lost with its AZ does not refuse connections: it just stops answering.
        # So "up" comes from the metadata (any live broker answers it, and it lists only
        # the live ones), each broker's rack is learned once, and the group list falls back
        # to the last one read (each group is then asked of its coordinator, alive).
        cluster = admin.list_topics(timeout=10)
        up = {str(broker) for broker in cluster.brokers}
        if up - set(self.brokers_seen):
            try:
                described = admin.describe_cluster(request_timeout=3).result(5)
                self.brokers_seen |= {str(node.id): node.rack or "" for node in described.nodes}
            except (KafkaException, TimeoutError) as error:
                log.info("metrics: racks not read yet (%r)", error)
        brokers = GaugeMetricFamily("payments_kafka_broker_up", "1 if the broker answers",
                                    labels=["broker", "rack"])  # fmt: skip
        for broker, rack in sorted(self.brokers_seen.items()):
            brokers.add_metric([broker, rack], 1 if broker in up else 0)

        metadata = cluster.topics
        ours = [name for name in topics.all_topics(prefix) if name in metadata]
        replicas = GaugeMetricFamily("payments_kafka_partition_replicas", "Replicas per partition",
                                     labels=["topic", "partition"])  # fmt: skip
        isr = GaugeMetricFamily("payments_kafka_partition_isr", "In-sync replicas per partition",
                                labels=["topic", "partition"])  # fmt: skip
        partitions, under = [], 0
        for name in ours:
            for number, part in metadata[name].partitions.items():
                partitions.append(TopicPartition(name, number))
                replicas.add_metric([self._name(name), str(number)], len(part.replicas))
                isr.add_metric([self._name(name), str(number)], len(part.isrs))
                under += len(part.isrs) < len(part.replicas)

        latest = _offsets(admin, partitions, OffsetSpec.latest())
        earliest = _offsets(admin, partitions, OffsetSpec.earliest())
        messages = CounterMetricFamily("payments_kafka_topic_messages",
                                       "Messages written to the topic (end offsets summed)",
                                       labels=["topic"])  # fmt: skip
        for name in ours:
            total = sum(end for (topic, _), end in latest.items() if topic == name)
            messages.add_metric([self._name(name)], total)

        lag = GaugeMetricFamily("payments_kafka_consumer_lag",
                                "Messages the group has not committed yet",
                                labels=["group", "topic", "partition"])  # fmt: skip
        owner = GaugeMetricFamily("payments_kafka_partition_owner",
                                  "1 for the consumer that owns the partition now",
                                  labels=["group", "topic", "partition", "owner"])  # fmt: skip
        try:
            listed = admin.list_consumer_groups(request_timeout=3).result(5).valid
            self.groups = sorted(g.group_id for g in listed if g.group_id.startswith(prefix))
        except (KafkaException, TimeoutError) as error:
            log.info("metrics: consumer groups not listed (%r): the last list is used", error)
        groups = self.groups
        described = admin.describe_consumer_groups(groups) if groups else {}
        dlq_done: dict[str, int] = {}
        for group in groups:
            request = [ConsumerGroupTopicPartitions(group)]
            committed = {
                (tp.topic, tp.partition): tp.offset
                for tp in next(iter(admin.list_consumer_group_offsets(request).values()))
                .result(10).topic_partitions
            }  # fmt: skip
            members = described[group].result(10).members
            assigned = {(tp.topic, tp.partition): member.client_id
                        for member in members
                        for tp in member.assignment.topic_partitions}  # fmt: skip
            for key in sorted(set(committed) | set(assigned)):
                if key not in latest:
                    continue
                done = committed.get(key, -1)
                done = done if done >= 0 else earliest.get(key, 0)
                labels = [self._name(group), self._name(key[0]), str(key[1])]
                lag.add_metric(labels, max(latest[key] - done, 0))
                if key in assigned:
                    owner.add_metric([*labels, assigned[key]], 1)
                if group.endswith(".replay"):
                    dlq_done[key[0]] = dlq_done.get(key[0], 0) + done

        waiting = GaugeMetricFamily(
            "payments_dlq_waiting", "Messages in a DLQ not replayed yet", labels=["topic"]
        )
        for name in ours:
            if name.endswith(".dlq"):
                written = sum(end for (t, _), end in latest.items() if t == name)
                start = sum(begin for (t, _), begin in earliest.items() if t == name)
                waiting.add_metric([self._name(name)], written - dlq_done.get(name, start))
        return [brokers, replicas, isr,
                GaugeMetricFamily("payments_kafka_under_replicated_partitions",
                                  "Partitions with fewer in-sync replicas than replicas",
                                  value=under),
                messages, lag, owner, waiting]  # fmt: skip


def _offsets(admin: AdminClient, partitions: list[TopicPartition], spec) -> dict:
    if not partitions:
        return {}
    futures = admin.list_offsets({tp: spec for tp in partitions}, request_timeout=3)
    return {(tp.topic, tp.partition): future.result(5).offset for tp, future in futures.items()}
