"""Run the saga over Kafka in one process: the outbox relay, the orchestrator and the step
services, each in its own thread with its own consumer and database connection.

    python -m payments.runtime    # needs `make up`; Ctrl-C stops it

`main` also serves the orders API (port 8080) and, unless PAYMENTS_START_SIMS=0, the
simulators (port 12111), with stripe-sim's webhooks pointed at the API. The payment and
fulfillment services call the simulators over HTTP, exactly as they would call the real
providers. In the cloud each service becomes its own container; the code does not change.
"""

import contextlib
import itertools
import logging
import os
import signal
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import httpx
import prometheus_client
import psycopg
from confluent_kafka.admin import AdminClient

from payments import api, load, metrics, notice, relay, stock, store, topics
from payments.breaker import Breakers
from payments.fulfillment import FulfillmentService
from payments.local import ScriptedService
from payments.payment import PaymentService, stripe_client
from payments.saga import Outcome, Status, Step
from payments.serving import Background
from payments.worker import Handler, Worker, WorkerKilled, make_worker

BOOTSTRAP = os.environ.get("PAYMENTS_KAFKA", "localhost:29092,localhost:29093,localhost:29094")
DATABASE = os.environ.get(
    "PAYMENTS_DATABASE", "postgresql://payments:payments@localhost:25432/payments"
)
SIMS_PORT = int(os.environ.get("SIM_PORT", "12111"))
API_PORT = int(os.environ.get("PAYMENTS_API_PORT", "8080"))
METRICS_PORT = int(os.environ.get("PAYMENTS_METRICS_PORT", "9464"))
BIND = os.environ.get("PAYMENTS_BIND", "127.0.0.1")  # 0.0.0.0 inside the container
SIMS = f"http://127.0.0.1:{SIMS_PORT}"
STRIPE_URL = os.environ.get("PAYMENTS_STRIPE_URL", SIMS)
STRIPE_KEY = os.environ.get("PAYMENTS_STRIPE_KEY", "sk_test_sim")  # the simulator takes any
NFE_URL = os.environ.get("PAYMENTS_NFE_URL", SIMS)
FRETE_URL = os.environ.get("PAYMENTS_FRETE_URL", SIMS)
RESTART_DELAY = 1.0  # seconds between restarts of the same worker
STALL_AFTER = float(os.environ.get("PAYMENTS_STALL_AFTER", "30"))  # seconds a group may own
# no partition before the watchdog replaces its consumers (a joining group takes about 10 s
# when a broker is down)
POOL_SIZE = int(os.environ.get("PAYMENTS_POOL_SIZE", "1"))  # consumers per service at start
KAFKA_SCRAPE = float(os.environ.get("PAYMENTS_KAFKA_SCRAPE", "5"))  # seconds; 2 in the demo
POOL_MAX = 8  # the demo's limit; past the partition count (6) the extra ones sit idle
log = logging.getLogger(__name__)
WEBHOOK_SECRET = os.environ.get("PAYMENTS_STRIPE_WEBHOOK_SECRET", "whsec_simulator_local")


SETTLED = {Status.COMPLETED, Status.CANCELLED, Status.NEEDS_ATTENTION}


def orchestrator(conn: psycopg.Connection, payload: dict) -> None:
    reply = store.reply_from_payload(payload)
    decision = store.handle_reply(conn, reply)
    if decision is None or not decision.accepted:
        return
    step = reply.command_id.split(":", 1)[1].split("#", 1)[0]  # "order:action#attempt"
    metrics.SAGA_STEPS.labels(step, reply.outcome.value).inc()
    status = decision.saga.status
    if step == Step.CAPTURE and reply.outcome is Outcome.OK:
        metrics.TIME_TO_CHARGE.observe(_age(conn, reply.order_id))
    if status in SETTLED:
        metrics.SAGAS_SETTLED.labels(status.value).inc()
        if status is Status.COMPLETED:
            metrics.TIME_TO_COMPLETE.observe(_age(conn, reply.order_id))


def _age(conn: psycopg.Connection, order_id: str) -> float:
    row = conn.execute(
        "select extract(epoch from now() - created_at) from orders where order_id = %s",
        (order_id,),
    ).fetchone()
    conn.rollback()  # end the read's transaction: workers hold one connection for long
    return float(row[0])


DEMO_CATALOG = [  # sku, price in cents, units: seeded by `make run` when missing
    ("SKU-DEMO", 1_999, 100),
    ("SKU-PHONE", 199_900, 5),
    ("SKU-CASE", 4_990, 50),
]


def provider_services(stripe_url: str = STRIPE_URL, nfe_url: str = NFE_URL,
                      frete_url: str = FRETE_URL, stripe_key: str = STRIPE_KEY,
                      timeout: float = 5.0,
                      breakers: Breakers | None = None) -> dict[str, Handler]:  # fmt: skip
    """The real services: Stripe through the official SDK, NF-e and shipping over HTTP,
    sharing one set of circuit breakers (one per provider)."""
    breakers = breakers or Breakers()
    for provider in ("stripe", "nfe", "frete"):  # so each circuit gauge exists from the start
        breakers[provider]
    return {
        "payment": PaymentService(stripe_client(stripe_url, stripe_key, timeout), breakers),
        "fulfillment": FulfillmentService(
            httpx.Client(timeout=timeout), nfe_url, frete_url, breakers
        ),  # fmt: skip
        "notice": notice.handle,
    }


def scripted_services() -> dict[str, ScriptedService]:
    """Fakes that succeed unless a test scripts a failure (no simulators needed)."""
    return {name: ScriptedService(name) for name in ("payment", "fulfillment", "notice")}


def handlers(services: dict[str, Handler]) -> dict[str, tuple[str, Handler]]:
    """Consumer name -> (topic, handler)."""
    return {
        "orchestrator": (store.REPLIES, orchestrator),
        "stock": ("saga.stock.commands", stock.handle),
        "payment": ("saga.payment.commands", services["payment"]),
        "fulfillment": ("saga.fulfillment.commands", services["fulfillment"]),
        "notice": ("saga.notice.commands", services["notice"]),
    }


@dataclass
class Slot:
    """One supervised thread: a worker or the relay. `make` builds a fresh one each time.
    Setting `stop` ends it for good: the runtime is closing or the pool shrank."""

    name: str
    make: Callable[[], Callable[[], None]] | None = None
    group: str = ""  # the consumer name ("payment"); empty for the relay
    level: int = 0
    stop: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    started: float = 0.0
    restarts: int = 0


@dataclass
class Runtime:
    bootstrap: str = BOOTSTRAP
    database: str = DATABASE
    prefix: str = ""
    delays: tuple[float, ...] = topics.RETRY_DELAYS
    services: dict[str, Handler] = field(default_factory=provider_services)
    partitions: int = topics.PARTITIONS
    replication: int = topics.REPLICATION
    wrap: Callable[[str, Handler], Handler] = lambda name, handler: handler  # tests inject faults
    restart_delay: float = RESTART_DELAY
    stall_after: float = STALL_AFTER
    observe_kafka: bool = False  # read Kafka's state for /metrics (lag, ISR, DLQ)
    pool_size: int = POOL_SIZE  # consumers per service on its main topic
    slots: list[Slot] = field(default_factory=list)
    current: dict[str, Worker] = field(default_factory=dict)  # slot name -> live worker
    stop: threading.Event = field(default_factory=threading.Event)
    events: deque = field(default_factory=lambda: deque(maxlen=1000))  # for the timeline
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _serial: itertools.count = field(default_factory=lambda: itertools.count(2), repr=False)
    _idle_since: dict[tuple[str, int], float] = field(default_factory=dict, repr=False)

    @property
    def workers(self) -> list[Worker]:
        return list(self.current.values())

    @property
    def restarts(self) -> int:
        return sum(slot.restarts for slot in self.slots)

    def start(self) -> "Runtime":
        with psycopg.connect(self.database) as conn:
            store.migrate(conn)
        topics.ensure(AdminClient({"bootstrap.servers": self.bootstrap}), self.prefix,
                      self.partitions, self.replication)  # fmt: skip
        self.producer = relay.producer(self.bootstrap)
        self.routes = {name: (topic, self.wrap(name, handler))
                       for name, (topic, handler) in handlers(self.services).items()}  # fmt: skip
        for name in self.routes:
            for level in range(len(self.delays) + 1):
                self.slots.append(self._slot(f"{name}-{level}", name, level))
            for _ in range(1, self.pool_size):
                self.slots.append(self._slot(f"{name}-0.{next(self._serial)}", name, 0))
            metrics.POOL.labels(name).set(self.pool_size)
        relay_slot = Slot("relay")
        relay_slot.make = partial(self._relay, relay_slot)
        self.slots.append(relay_slot)
        for slot in self.slots:
            self._launch(slot)
        self.supervisor = threading.Thread(target=self._supervise, name="supervisor", daemon=True)
        self.supervisor.start()
        self.collectors = [metrics.CircuitCollector(self.breakers).register()]
        if self.observe_kafka:
            self.collectors.append(
                metrics.KafkaCollector(self.bootstrap, self.prefix, KAFKA_SCRAPE).start()
            )
        return self

    def close(self, timeout: float = 15.0) -> None:
        self.stop.set()
        for slot in self.slots:
            slot.stop.set()
        for collector in getattr(self, "collectors", []):
            if isinstance(collector, metrics.KafkaCollector):
                collector.close()
            else:
                collector.unregister()
        self.supervisor.join(timeout)
        for slot in self.slots:
            if slot.thread:
                slot.thread.join(timeout)

    def __enter__(self) -> "Runtime":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    def breakers(self) -> dict[str, dict]:
        found = {}
        for service in self.services.values():
            if isinstance(getattr(service, "breakers", None), Breakers):
                found |= service.breakers.snapshot()
        return found

    # The consumer pool: how many consumers each service runs on its main topic.

    def pool(self) -> dict[str, list[dict]]:
        """Each service's main-topic consumers and the partitions each one owns now."""
        with self._lock:
            found: dict[str, list[dict]] = {name: [] for name in self.routes}
            for slot in self.slots:
                worker = self.current.get(slot.name)
                if slot.group and slot.level == 0 and worker is not None:
                    found[slot.group].append({"consumer": worker.client_id,
                                              "partitions": sorted(worker.assigned)})  # fmt: skip
            return found

    def scale(self, count: int, groups: tuple[str, ...] | None = None) -> dict[str, int]:
        """Run `count` consumers (1 to POOL_MAX) on each service's main topic. A new consumer
        joins the group and the brokers hand it partitions (a rebalance); a removed one
        leaves cleanly, after its current message, and its partitions move to the others."""
        if not 1 <= count <= POOL_MAX:
            raise ValueError(f"consumers per service: 1 to {POOL_MAX}")
        changed = {}
        with self._lock:
            for group in groups or tuple(self.routes):
                mine = [s for s in self.slots if s.group == group and s.level == 0]
                for _ in range(len(mine), count):
                    slot = self._slot(f"{group}-0.{next(self._serial)}", group, 0)
                    self.slots.append(slot)
                    self._launch(slot)
                for slot in mine[count:][::-1]:  # the first one (`<group>-0`) always stays
                    slot.stop.set()
                    self.slots.remove(slot)
                    self.current.pop(slot.name, None)
                if len(mine) != count:
                    changed[group] = count
                    metrics.POOL.labels(group).set(count)
        if changed:
            self._event("scaled", consumers=count, groups=sorted(changed))
        return changed

    def kill(self, group: str = "payment") -> str:
        """Kill the busiest consumer of `group` right after its next message, before the
        offset commit: the supervisor replaces it and the message is delivered again."""
        with self._lock:
            workers = [self.current[s.name] for s in self.slots
                       if s.group == group and s.level == 0 and s.name in self.current]  # fmt: skip
            if not workers:
                raise ValueError(f"no consumer for {group}")
            victim = max(workers, key=lambda worker: len(worker.assigned))
            victim.kill_pending = True
        self._event("killed", consumer=victim.client_id, group=group)
        return victim.client_id

    def _event(self, kind: str, **detail) -> None:
        self.events.append({"at": time.time(), "kind": kind, **detail})

    def _rebalanced(self, worker: Worker, change: str, partitions: list[int]) -> None:
        if worker.level == 0:
            self._event(change, consumer=worker.client_id, group=worker.name,
                        partitions=partitions)  # fmt: skip

    def _slot(self, name: str, group: str, level: int) -> Slot:
        slot = Slot(name, group=group, level=level)
        slot.make = partial(self._worker, slot)
        return slot

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database)

    def _worker(self, slot: Slot):
        topic, handler = self.routes[slot.group]
        worker = make_worker(slot.group, topic, handler, self._connect, self.bootstrap,
                             self.producer, slot.level, self.prefix, self.delays)  # fmt: skip
        worker.on_rebalance = self._rebalanced
        with self._lock:
            previous = self.current.get(slot.name)
            if previous is not None:
                worker.stats = previous.stats  # counts survive a restart
            if slot.stop.is_set():  # removed while starting
                worker.conn.close()
                worker.kafka.close()
                return lambda: None
            self.current[slot.name] = worker

        def run() -> None:
            try:
                worker.run(slot.stop)
            finally:
                worker.conn.close()

        return run

    def _relay(self, slot: Slot):
        conn = self._connect()
        publisher = relay.KafkaPublisher(relay.producer(self.bootstrap), self.prefix)

        def run() -> None:
            try:
                relay.run(conn, publisher, slot.stop)
            finally:
                conn.close()

        return run

    def _launch(self, slot: Slot) -> None:
        def target() -> None:
            try:
                slot.make()()  # built inside the thread: a failure to connect is a dead slot
            except WorkerKilled as killed:
                log.warning("%s; the supervisor restarts it", killed)
            except Exception:
                log.exception("%s crashed; the supervisor restarts it", slot.name)

        slot.started = time.monotonic()
        slot.thread = threading.Thread(target=target, name=slot.name, daemon=True)
        slot.thread.start()

    def _supervise(self) -> None:
        """Restart any worker or relay whose thread ended while the runtime is running: a
        crash, a lost database connection, a consumer killed mid-step, or one the watchdog
        replaced (`_watch_assignments`). The new consumer joins the same group and resumes
        from the last committed offset."""
        while not self.stop.wait(0.2):
            with self._lock:
                slots = list(self.slots)
            for slot in slots:
                if slot.thread.is_alive() or slot.stop.is_set() or self.stop.is_set():
                    continue
                if time.monotonic() - slot.started < self.restart_delay:
                    continue
                slot.restarts += 1
                metrics.RESTARTS.labels(slot.name).inc()
                log.warning("%s stopped; restarting it (restart %d)", slot.name, slot.restarts)
                self._launch(slot)
            self._watch_assignments()

    def _watch_assignments(self, now: float | None = None) -> None:
        """Replace the consumers of a group that has owned no partition for `stall_after`.

        A topic always has partitions, so a group with a live consumer owns some within
        seconds of joining, even when no message arrives. A group can stay empty, though,
        when the broker coordinating it dies while a consumer is joining: librdkafka 2.16
        then, rarely (1 in 36 tries in that window), never asks the new coordinator. The
        consumer keeps polling without an error and its messages wait in the topic. The
        watchdog sets `recreate`: the worker leaves its loop and closes, the supervisor
        starts a new one, which joins the group and resumes from the last committed offset.
        """
        now = time.monotonic() if now is None else now
        groups: dict[tuple[str, int], list[Worker]] = {}
        with self._lock:
            for slot in self.slots:
                worker = self.current.get(slot.name)
                if (not slot.group or worker is None or worker.recreate or slot.stop.is_set()
                        or slot.thread is None or not slot.thread.is_alive()):  # fmt: skip
                    continue
                groups.setdefault((slot.group, slot.level), []).append(worker)
        for key in set(self._idle_since) - set(groups):
            del self._idle_since[key]  # a group between restarts: time it again
        for key, workers in groups.items():
            if any(worker.assigned for worker in workers):
                self._idle_since.pop(key, None)
                continue
            since = self._idle_since.setdefault(key, now)
            if now - since < self.stall_after:
                continue
            del self._idle_since[key]
            for worker in workers:
                worker.recreate = True
            group, level = key
            metrics.RECREATED.labels(group, str(level)).inc()
            log.warning("%s (level %d) owned no partition for %.0f s; replacing %d consumer(s)",
                        group, level, now - since, len(workers))  # fmt: skip
            self._event("recreated", group=group, level=level,
                        consumers=[worker.client_id for worker in workers])  # fmt: skip


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    servers = []
    if os.environ.get("PAYMENTS_START_SIMS", "1") != "0":
        from sims.app import create_app as create_sims  # the simulators are dev-only here

        webhooks = f"http://127.0.0.1:{API_PORT}/webhooks/stripe"
        sims = create_sims(webhook_url=webhooks, webhook_secret=WEBHOOK_SECRET,
                           latency_ms=float(os.environ.get("SIM_LATENCY_MS", "40")))  # fmt: skip
        servers.append(Background(sims, SIMS_PORT, BIND).start())
    prometheus_client.start_http_server(METRICS_PORT, addr=BIND)
    metrics.DatabaseCollector(DATABASE).register()
    runtime = Runtime(observe_kafka=True).start()
    controller = load.LoadController(
        DATABASE, runtime, sims_url=SIMS if servers else None,
        prometheus_url=os.environ.get("PAYMENTS_PROMETHEUS"),  # recordings need it
        zones_url=os.environ.get("PAYMENTS_ZONES"),  # the "take down an AZ" button needs it
        recordings=Path(os.environ.get("PAYMENTS_RECORDINGS", "recordings")),
    )  # fmt: skip
    app = api.create_app(DATABASE, WEBHOOK_SECRET, controller)
    servers.append(Background(app, API_PORT, BIND).start())
    with psycopg.connect(DATABASE) as conn, conn.transaction():
        conn.cursor().executemany(
            "insert into inventory (sku, price_cents, available) values (%s, %s, %s)"
            " on conflict (sku) do nothing",
            DEMO_CATALOG,
        )
    print(f"saga running: {len(runtime.workers)} consumers and the relay;"
          f" API on :{API_PORT}, simulators on :{SIMS_PORT}, metrics on :{METRICS_PORT};"
          " Ctrl-C stops")  # fmt: skip
    signal.signal(signal.SIGTERM, lambda *_: runtime.stop.set())
    with contextlib.suppress(KeyboardInterrupt):
        runtime.stop.wait()
    controller.close()
    runtime.close()
    for server in servers:
        server.stop()


if __name__ == "__main__":
    main()
