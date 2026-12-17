"""The chaos buttons, as tests over the real cluster and the simulators.

| Button | Test |
|---|---|
| SEFAZ down | `test_sefaz_down_pauses_instead_of_dead_lettering` |
| Stripe down before the capture | `test_stripe_down_waits_and_cancels_nothing` |
| Consumer killed mid-step | `test_a_consumer_killed_mid_step_is_replaced_and_charges_once` |
| Take down AZ b | `test_an_az_down_loses_no_acknowledged_write` |
| Poison message | `test_kafka.py::test_poison_messages_go_straight_to_the_dlq` |
| Duplicate webhook | `test_providers.py::test_webhooks_duplicated_or_out_of_order` |
| Declined card | `test_providers.py::test_a_declined_card_cancels_and_charges_nothing` |
| Out of stock | `test_providers.py::test_out_of_stock_never_reaches_stripe` |
"""

import subprocess
import time
from pathlib import Path

import httpx
import pytest
from confluent_kafka.admin import AdminClient
from test_kafka import DELAYS, available, order, wait_for

from payments import store
from payments.breaker import Breakers
from payments.runtime import Runtime, provider_services, scripted_services
from payments.saga import Status

pytestmark = [pytest.mark.kafka, pytest.mark.postgres]

COMPOSE = Path(__file__).resolve().parent.parent / "compose.yaml"


class ConsumerKilled(BaseException):
    """Not an Exception: nothing in the worker catches it, as nothing catches a SIGKILL."""


def chaos_runtime(kafka_bootstrap, postgres_url, prefix, services, **kwargs) -> Runtime:
    return Runtime(kafka_bootstrap, postgres_url, prefix=prefix, delays=DELAYS, partitions=3,
                   services=services, restart_delay=0.3, **kwargs)  # fmt: skip


def services_with(stack, cooldown: float = 1.0) -> dict:
    breakers = Breakers(threshold=3, cooldown=cooldown)
    return provider_services(stack.sims, stack.sims, stack.sims, timeout=2.0, breakers=breakers)


def fault(stack, target: str, mode: str | None, count: int | None = None) -> None:
    if mode is None:
        httpx.delete(f"{stack.sims}/_sim/faults", params={"target": target})
    else:
        body = {"target": target, "mode": mode, "count": count}
        httpx.post(f"{stack.sims}/_sim/faults", json=body).raise_for_status()


def sims_stats(stack) -> dict:
    return httpx.get(f"{stack.sims}/_sim/stats").json()


def in_flight(conn, order_ids) -> set[str]:
    return {store.get_saga(conn, oid).in_flight for oid in order_ids}


def wait_until(condition, timeout: float = 30.0, every: float = 0.2) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(every)


def stats_of(rt: Runtime, name: str, field: str) -> int:
    return sum(getattr(w.stats, field) for w in rt.workers if w.name == name)


def test_sefaz_down_pauses_instead_of_dead_lettering(
    kafka_bootstrap, postgres_url, prefix, conn, stack
):
    """The tax authority is down: invoices wait in the topic (the payment stays captured,
    nothing goes to the DLQ), and the backlog drains when it comes back."""
    services = services_with(stack)
    fault(stack, "nfe", "down")
    with chaos_runtime(kafka_bootstrap, postgres_url, prefix, services) as rt:
        ids = [store.create_order(conn, f"idem-chaos-sefaz-{n}", order(n)).order_id
               for n in range(8)]  # fmt: skip
        wait_until(lambda: in_flight(conn, ids) == {"issue_invoice"})
        wait_until(lambda: rt.breakers()["nfe"]["state"] != "closed")
        time.sleep(2.5)  # two cooldowns: probes fail, the breaker reopens, nothing moves
        assert stats_of(rt, "fulfillment", "paused") >= 1
        assert stats_of(rt, "fulfillment", "dead") == 0
        assert stats_of(rt, "fulfillment", "retried") <= 3  # only until the breaker opened
        assert sims_stats(stack)["stripe"]["captured_orders"] == 8  # captured, not refunded
        assert {store.get_saga(conn, i).status for i in ids} == {Status.RUNNING}

        fault(stack, "nfe", None)  # SEFAZ is back
        found = wait_for(conn, ids)
    assert set(found.values()) == {Status.COMPLETED}
    stats = sims_stats(stack)
    assert stats["nfe"]["invoices"] == 8 and stats["stripe"]["refunds"] == 0
    assert rt.breakers()["nfe"]["state"] == "closed" and rt.breakers()["nfe"]["opened"] >= 1


def test_stripe_down_waits_and_cancels_nothing(kafka_bootstrap, postgres_url, prefix, conn, stack):
    """Before the capture, an outage is not a decline: the orders wait, none is cancelled."""
    services = services_with(stack)
    fault(stack, "stripe", "down")
    with chaos_runtime(kafka_bootstrap, postgres_url, prefix, services) as rt:
        ids = [store.create_order(conn, f"idem-chaos-stripe-{n}", order(n)).order_id
               for n in range(4)]  # fmt: skip
        wait_until(lambda: rt.breakers().get("stripe", {}).get("state") == "open")
        time.sleep(1.5)
        assert in_flight(conn, ids) == {"authorize_payment"}
        assert {store.get_saga(conn, i).status for i in ids} == {Status.RUNNING}
        assert stats_of(rt, "payment", "dead") == 0
        fault(stack, "stripe", None)
        found = wait_for(conn, ids)
    assert set(found.values()) == {Status.COMPLETED}
    assert sims_stats(stack)["stripe"]["captured_orders"] == 4
    assert available(conn) == 46


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_consumer_killed_mid_step_is_replaced_and_charges_once(
    kafka_bootstrap, postgres_url, prefix, conn, stack
):
    """The payment consumer dies after Stripe captured but before its transaction and
    offset were committed. The supervisor starts a new one, the capture command comes
    back, and Stripe answers it from the saved idempotent response: one charge."""
    killed: list[str] = []

    def kill_once_after_capture(name, handler):
        def wrapped(c, payload):
            if name == "payment" and payload["action"] == "capture_payment" and not killed:
                killed.append(payload["order_id"])
                with c.transaction():  # the handler's own transaction nests in this one
                    handler(c, payload)  # Stripe captures; the reply is queued
                    raise ConsumerKilled()  # ...and the process dies: nothing commits
            handler(c, payload)

        return wrapped

    with chaos_runtime(kafka_bootstrap, postgres_url, prefix, services_with(stack),
                       wrap=kill_once_after_capture) as rt:  # fmt: skip
        ids = [store.create_order(conn, f"idem-chaos-kill-{n}", order(n)).order_id
               for n in range(3)]  # fmt: skip
        found = wait_for(conn, ids)
    assert set(found.values()) == {Status.COMPLETED}
    assert killed and rt.restarts >= 1
    stripe = sims_stats(stack)["stripe"]
    assert stripe["captured_orders"] == 3 and stripe["orders_charged_twice"] == 0
    assert stripe["idempotent_replays"] >= 1  # the redelivered capture got the saved answer
    assert max(stack.state.stripe.captures.values()) == 1


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", "-f", str(COMPOSE), *args], check=True,
                   capture_output=True, timeout=180)  # fmt: skip


def test_an_az_down_loses_no_acknowledged_write(kafka_bootstrap, postgres_url, prefix, conn):
    """Kill the broker in az-b (no clean shutdown) while orders flow. With 3 replicas,
    min.insync.replicas=2 and acks=all, every write acknowledged before or during the
    outage survives, and the saga keeps going on the two remaining AZs."""
    rt = chaos_runtime(kafka_bootstrap, postgres_url, prefix, scripted_services())
    with rt:
        before = [store.create_order(conn, f"idem-chaos-az-a{n}", order(n)).order_id
                  for n in range(10)]  # fmt: skip
        compose("kill", "kafka-2")
        try:
            during = [store.create_order(conn, f"idem-chaos-az-b{n}", order(n)).order_id
                      for n in range(10)]  # fmt: skip
            found = wait_for(conn, before + during, timeout=150)
            admin = AdminClient({"bootstrap.servers": kafka_bootstrap})
            replies = admin.list_topics(timeout=10).topics[rt.prefix + "saga.replies"]
            isr = {len(p.isrs) for p in replies.partitions.values()}
        finally:
            compose("up", "-d", "--wait", "kafka-2")
    assert set(found.values()) == {Status.COMPLETED}
    assert isr == {2}  # each partition kept writing with the two AZs left
    assert available(conn) == 30
    assert sum(len(f.calls) for f in rt.services.values()) == 20 * 2 + 20 * 2 + 20
