"""The saga over the real 3-broker cluster: relay, consumers, retries, DLQ and replay.

Needs `make up` (skipped otherwise) and Docker for Postgres. Every test gets its own topic
prefix, so tests never read each other's messages on the shared cluster.
"""

import json
import time
import uuid

import pytest
from confluent_kafka.admin import AdminClient, ConfigResource, ResourceType

from payments import relay, store, topics
from payments import runtime as runtime_module
from payments.local import ScriptedService
from payments.runtime import Runtime, handlers, scripted_services
from payments.saga import Status
from payments.store import Item, OrderRequest
from payments.worker import consumer, replay_dlq, workers_for

pytestmark = [pytest.mark.kafka, pytest.mark.postgres]

DELAYS = (0.3, 0.6)  # retry delays for tests; production waits 5 s and 1 min
SETTLED = {Status.COMPLETED, Status.CANCELLED, Status.NEEDS_ATTENTION}


def order(n: int) -> OrderRequest:
    return OrderRequest(f"cust_{n:03d}", (Item("SKU-CASE", 1),), "pm_card_visa")


def runtime(kafka_bootstrap, postgres_url, prefix, **kwargs) -> Runtime:
    kwargs.setdefault("services", scripted_services())
    return Runtime(kafka_bootstrap, postgres_url, prefix=prefix, delays=DELAYS, partitions=3,
                   **kwargs)  # fmt: skip


def wait_for(conn, order_ids, statuses=SETTLED, timeout=60.0) -> dict[str, Status]:
    deadline = time.monotonic() + timeout
    while True:
        found = {oid: store.get_saga(conn, oid).status for oid in order_ids}
        if all(status in statuses for status in found.values()):
            return found
        if time.monotonic() > deadline:
            raise AssertionError(f"not settled in {timeout}s: {found}")
        time.sleep(0.2)


def read_all(bootstrap: str, topic: str, expect: int, timeout: float = 20.0) -> list:
    reader = consumer(bootstrap, f"{topic}.reader-{uuid.uuid4().hex[:6]}")  # under the prefix
    reader.subscribe([topic])
    found, deadline = [], time.monotonic() + timeout
    try:
        while len(found) < expect and time.monotonic() < deadline:
            message = reader.poll(0.5)
            if message is not None and not message.error():
                found.append(message)
    finally:
        reader.close()
    return found


def available(conn, sku="SKU-CASE") -> int:
    return conn.execute("select available from inventory where sku = %s", (sku,)).fetchone()[0]


def test_topics_are_replicated_across_the_three_azs(kafka_bootstrap, prefix):
    admin = AdminClient({"bootstrap.servers": kafka_bootstrap})
    topics.ensure(admin, prefix, partitions=3)
    racks = {n.id: n.rack for n in admin.describe_cluster().result(10).nodes}
    metadata = admin.list_topics(timeout=10).topics
    name = prefix + "saga.payment.commands"
    for partition in metadata[name].partitions.values():
        assert len(partition.replicas) == 3
        assert {racks[r] for r in partition.replicas} == {"az-a", "az-b", "az-c"}
    resource = ConfigResource(ResourceType.TOPIC, name)
    config = admin.describe_configs([resource])[resource].result(10)
    assert config["min.insync.replicas"].value == "2"
    assert len(topics.ensure(admin, prefix, partitions=3)) == 0  # idempotent


def test_orders_complete_over_kafka(kafka_bootstrap, postgres_url, prefix, conn):
    with runtime(kafka_bootstrap, postgres_url, prefix) as rt:
        ids = [store.create_order(conn, f"idem-k-{n}", order(n)).order_id for n in range(10)]
        assert set(wait_for(conn, ids).values()) == {Status.COMPLETED}
    assert available(conn) == 40
    for fake in rt.services.values():
        assert len(fake.calls) == len(set(fake.calls)) == 10 * (2 if fake.name != "notice" else 1)


class NeverJoins:
    """Wraps a real consumer but never subscribes it: it polls, owns no partition and
    reports no error, like a consumer whose join was lost with the group's coordinator."""

    def __init__(self, kafka) -> None:
        self.kafka = kafka

    def subscribe(self, *_args, **_kwargs) -> None:
        pass

    def __getattr__(self, name):
        return getattr(self.kafka, name)


def test_a_consumer_that_never_joins_its_group_is_replaced(
    kafka_bootstrap, postgres_url, prefix, conn, monkeypatch
):
    """The orchestrator's first consumer never joins: the sagas would wait at their first
    step for good. The watchdog sees a group without partitions, replaces the consumer, and
    the new one finishes every order."""
    real_make_worker, stuck = runtime_module.make_worker, []

    def make_worker(name, *args, **kwargs):
        made = real_make_worker(name, *args, **kwargs)
        if name == "orchestrator" and made.level == 0 and not stuck:
            stuck.append(made.client_id)
            made.kafka = NeverJoins(made.kafka)
        return made

    monkeypatch.setattr(runtime_module, "make_worker", make_worker)
    with runtime(kafka_bootstrap, postgres_url, prefix, stall_after=3) as rt:
        ids = [store.create_order(conn, f"idem-stall-{n}", order(n)).order_id for n in range(5)]
        assert set(wait_for(conn, ids).values()) == {Status.COMPLETED}
    # Other groups may be replaced too: with stall_after=3, a slow CI runner can take longer
    # than that to hand a group its partitions. Replacing them is harmless.
    replaced = [e for e in rt.events if e["kind"] == "recreated"
                and (e["group"], e["level"]) == ("orchestrator", 0)]  # fmt: skip
    assert stuck and replaced and replaced[0]["consumers"] == stuck


def test_a_transient_error_is_retried_then_succeeds(kafka_bootstrap, postgres_url, prefix, conn):
    failures = {"left": 2}

    def flaky(name, handler):
        def wrapped(c, payload):
            if name == "stock" and failures["left"] > 0:
                failures["left"] -= 1
                raise ConnectionError("stock database briefly unreachable")
            handler(c, payload)

        return wrapped

    with runtime(kafka_bootstrap, postgres_url, prefix, wrap=flaky) as rt:
        oid = store.create_order(conn, "idem-k-retry", order(1)).order_id
        assert wait_for(conn, [oid])[oid] is Status.COMPLETED
    stock_workers = sorted((w for w in rt.workers if w.name == "stock"), key=lambda w: w.level)
    assert [w.stats.retried for w in stock_workers] == [1, 1, 0]  # main → retry.1 → retry.2
    assert available(conn) == 49


def test_exhausted_retries_go_to_the_dlq_and_replay_finishes(
    kafka_bootstrap, postgres_url, prefix, conn
):
    broken = {"on": True}

    def payment_down(name, handler):
        def wrapped(c, payload):
            if name == "payment" and broken["on"]:
                raise TimeoutError("payment provider timed out")
            handler(c, payload)

        return wrapped

    with runtime(kafka_bootstrap, postgres_url, prefix, wrap=payment_down) as rt:
        oid = store.create_order(conn, "idem-k-dlq", order(2)).order_id
        dlq = rt.prefix + topics.dlq_topic("saga.payment.commands")
        (dead,) = read_all(kafka_bootstrap, dlq, expect=1)
        headers = dict(dead.headers())
        assert headers["x-original-topic"] == b"saga.payment.commands"
        assert headers["x-attempt"] == b"3" and b"TimeoutError" in headers["x-error"]
        assert json.loads(dead.value())["action"] == "authorize_payment"
        assert store.get_saga(conn, oid).status is Status.RUNNING  # waiting, not cancelled

        broken["on"] = False  # the provider is back
        producer = relay.producer(kafka_bootstrap)
        assert replay_dlq(kafka_bootstrap, "saga.payment.commands", producer, rt.prefix) == 1
        assert wait_for(conn, [oid])[oid] is Status.COMPLETED


def test_poison_messages_go_straight_to_the_dlq(kafka_bootstrap, postgres_url, prefix, conn):
    with runtime(kafka_bootstrap, postgres_url, prefix) as rt:
        producer = relay.producer(kafka_bootstrap)
        source = rt.prefix + "saga.stock.commands"
        producer.produce(source, key=b"x", value=b"{not json")
        producer.produce(source, key=b"y", value=json.dumps({"order_id": "ord_x"}).encode())
        producer.flush(10)
        oid = store.create_order(conn, "idem-k-poison", order(3)).order_id
        assert wait_for(conn, [oid])[oid] is Status.COMPLETED  # the rest keeps flowing
        dead = read_all(kafka_bootstrap, rt.prefix + "saga.stock.commands.dlq", expect=2)
    errors = sorted(dict(m.headers())["x-error"].decode() for m in dead)
    assert errors[0].startswith("PoisonMessage: missing") and "not JSON" in errors[1]
    assert all(dict(m.headers())["x-attempt"] == b"1" for m in dead)  # no retries wasted


def test_a_redelivered_command_changes_nothing(kafka_bootstrap, postgres_url, prefix, conn):
    """A consumer that handled a message but died before committing gets it again."""
    rt = runtime(kafka_bootstrap, postgres_url, prefix)
    topics.ensure(AdminClient({"bootstrap.servers": kafka_bootstrap}), rt.prefix, 3)
    publisher = relay.KafkaPublisher(relay.producer(kafka_bootstrap), rt.prefix)
    store.create_order(conn, "idem-k-redeliver", order(4))
    assert publisher.publish_batch(conn) == 1
    (message,) = read_all(kafka_bootstrap, rt.prefix + "saga.stock.commands", expect=1)

    (worker, *_) = workers_for("stock", "saga.stock.commands",
                               handlers({"payment": None, "fulfillment": None,
                                         "notice": None})["stock"][1],
                               lambda: conn, kafka_bootstrap, relay.producer(kafka_bootstrap),
                               rt.prefix, DELAYS)  # fmt: skip
    assert worker.process(message) == "handled"
    assert worker.process(message) == "handled"  # the redelivery: the inbox drops it
    assert available(conn) == 49
    replies = conn.execute("select count(*) from outbox where topic = 'saga.replies'").fetchone()
    assert replies[0] == 1


def test_scripted_failures_still_compensate_over_kafka(kafka_bootstrap, postgres_url, prefix, conn):
    from payments.saga import Outcome

    services = {"payment": ScriptedService("payment", {"authorize_payment": [Outcome.FAILED]}),
                "fulfillment": ScriptedService("fulfillment"),
                "notice": ScriptedService("notice")}  # fmt: skip
    with runtime(kafka_bootstrap, postgres_url, prefix, services=services):
        oid = store.create_order(conn, "idem-k-declined", order(5)).order_id
        assert wait_for(conn, [oid])[oid] is Status.CANCELLED
    assert available(conn) == 50


def test_the_real_services_over_kafka(kafka_bootstrap, postgres_url, prefix, conn, stack):
    """The payment service (official Stripe SDK), fulfillment and notice over Kafka,
    against the simulators; one card declines, and SEFAZ is down for two attempts."""
    import httpx

    httpx.post(f"{stack.sims}/_sim/faults", json={"target": "nfe", "mode": "down", "count": 2})
    with runtime(kafka_bootstrap, postgres_url, prefix, services=stack.services) as rt:
        ids = [store.create_order(conn, f"idem-k-real-{n}", order(n)).order_id for n in range(4)]
        declined = OrderRequest("cust_999", (Item("SKU-CASE", 1),), "pm_card_visa_chargeDeclined")
        refused = store.create_order(conn, "idem-k-real-declined", declined).order_id
        found = wait_for(conn, [*ids, refused])
    assert [found[i] for i in ids] == [Status.COMPLETED] * 4
    assert found[refused] is Status.CANCELLED
    assert sum(w.stats.retried for w in rt.workers if w.name == "fulfillment") == 2
    stack.wait_for_webhooks()
    stats = httpx.get(f"{stack.sims}/_sim/stats").json()
    assert stats["stripe"]["captured_orders"] == 4 and stats["stripe"]["orders_charged_twice"] == 0
    assert (stats["nfe"]["invoices"], stats["frete"]["labels"]) == (4, 4)
    assert available(conn) == 46  # the declined order's unit came back
