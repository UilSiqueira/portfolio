"""The saga end to end over Postgres: orders, outbox, inbox and the stock service.

The in-process bus stands in for Kafka (slice 2 brings the brokers). It can deliver every
message twice, which is what a real at-least-once transport may do.
"""

import threading

import psycopg
import pytest

from payments import stock, store
from payments.local import Bus, ScriptedService
from payments.saga import Outcome, Status, Step
from payments.store import IdempotencyConflict, InvalidOrder, Item, OrderRequest

pytestmark = pytest.mark.postgres

PHONE = OrderRequest("cust_001", (Item("SKU-PHONE", 1), Item("SKU-CASE", 2)), "pm_card_visa")


def services(**outcomes: dict) -> tuple[Bus, dict[str, ScriptedService]]:
    fakes = {name: ScriptedService(name, outcomes.get(name, {}))
             for name in ("payment", "fulfillment", "notice")}  # fmt: skip
    bus = Bus({
        "saga.stock.commands": stock.handle,
        "saga.payment.commands": fakes["payment"],
        "saga.fulfillment.commands": fakes["fulfillment"],
        "saga.notice.commands": fakes["notice"],
    })  # fmt: skip
    return bus, fakes


def available(conn, sku: str) -> int:
    return conn.execute("select available from inventory where sku = %s", (sku,)).fetchone()[0]


def actions(bus: Bus) -> list[str]:
    return [m.payload["action"] for m in bus.delivered if m.topic != store.REPLIES]


def test_order_amount_comes_from_the_catalog(conn):
    created = store.create_order(conn, "idem-0001", PHONE)
    assert created.amount_cents == 199_900 + 2 * 4_990
    (row,) = conn.execute("select topic, key, payload from outbox").fetchall()
    assert row[0] == "saga.stock.commands" and row[1] == created.order_id
    assert row[2]["idempotency_key"] == f"{created.order_id}:reserve_stock"


def test_idempotency_key(conn):
    first = store.create_order(conn, "idem-0002", PHONE)
    again = store.create_order(conn, "idem-0002", PHONE)
    assert again == store.Created(first.order_id, first.amount_cents, replayed=True)
    other = OrderRequest("cust_001", (Item("SKU-CASE", 1),), "pm_card_visa")
    with pytest.raises(IdempotencyConflict):
        store.create_order(conn, "idem-0002", other)
    assert conn.execute("select count(*) from orders").fetchone()[0] == 1
    assert conn.execute("select count(*) from outbox").fetchone()[0] == 1


@pytest.mark.parametrize(
    "items",
    [
        (),
        (Item("SKU-NOPE", 1),),
        (Item("SKU-CASE", 0),),
        (Item("SKU-CASE", 1), Item("SKU-CASE", 2)),
    ],
)
def test_invalid_orders_are_refused_before_anything_is_written(conn, items):
    with pytest.raises(InvalidOrder):
        store.create_order(conn, "idem-0003", OrderRequest("cust_001", items, "pm_card_visa"))
    assert conn.execute("select count(*) from orders").fetchone()[0] == 0


def test_concurrent_requests_with_one_key_make_one_order(postgres_url, conn):
    results, errors = [], []

    def place():
        try:
            with psycopg.connect(postgres_url) as own:
                results.append(store.create_order(own, "idem-race", PHONE).order_id)
        except Exception as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=place) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and len(set(results)) == 1
    assert conn.execute("select count(*) from orders").fetchone()[0] == 1


def test_happy_path_completes_all_six_steps(conn):
    bus, _ = services()
    order = store.create_order(conn, "idem-0010", PHONE).order_id
    bus.run(conn)
    state = store.get_saga(conn, order)
    assert state.status is Status.COMPLETED
    assert actions(bus) == [s.value for s in Step]
    assert (available(conn, "SKU-PHONE"), available(conn, "SKU-CASE")) == (4, 48)
    assert "capture_payment" in state.data  # what the payment service returned is kept


def test_out_of_stock_cancels_and_charges_nothing(conn):
    bus, fakes = services()
    big = OrderRequest("cust_002", (Item("SKU-CASE", 1), Item("SKU-CABLE", 3)), "pm_card_visa")
    order = store.create_order(conn, "idem-0011", big).order_id
    bus.run(conn)
    assert store.get_saga(conn, order).status is Status.CANCELLED
    assert fakes["payment"].calls == []
    assert (available(conn, "SKU-CASE"), available(conn, "SKU-CABLE")) == (50, 2)  # all or none


def test_declined_card_releases_the_stock(conn):
    bus, fakes = services(payment={"authorize_payment": [Outcome.FAILED]})
    order = store.create_order(conn, "idem-0012", PHONE).order_id
    bus.run(conn)
    assert store.get_saga(conn, order).status is Status.CANCELLED
    assert actions(bus) == ["reserve_stock", "authorize_payment", "release_stock"]
    assert (available(conn, "SKU-PHONE"), available(conn, "SKU-CASE")) == (5, 50)


def test_capture_failure_cancels_the_authorization_then_releases(conn):
    bus, fakes = services(payment={"capture_payment": [Outcome.FAILED]})
    order = store.create_order(conn, "idem-0013", PHONE).order_id
    bus.run(conn)
    assert store.get_saga(conn, order).status is Status.CANCELLED
    assert actions(bus)[-2:] == ["cancel_authorization", "release_stock"]
    assert available(conn, "SKU-PHONE") == 5


def test_sefaz_down_after_the_pivot_waits_and_never_refunds(conn):
    bus, fakes = services(fulfillment={"issue_invoice": [Outcome.FAILED, Outcome.OK]})
    order = store.create_order(conn, "idem-0014", PHONE).order_id
    bus.run(conn)
    stuck = store.get_saga(conn, order)
    assert stuck.status is Status.NEEDS_ATTENTION and stuck.captured
    assert "cancel_authorization" not in actions(bus) and "release_stock" not in actions(bus)
    assert available(conn, "SKU-PHONE") == 4  # the goods stay reserved for the paid order

    assert store.retry(conn, order).accepted
    bus.run(conn)
    assert store.get_saga(conn, order).status is Status.COMPLETED
    key = f"{order}:issue_invoice"
    assert fakes["fulfillment"].calls.count(key) == 2  # same key both times: one NF-e at most


def test_every_message_delivered_twice_changes_nothing(conn):
    bus, fakes = services()
    bus.duplicate = lambda message: True
    order = store.create_order(conn, "idem-0015", PHONE).order_id
    bus.run(conn)
    assert store.get_saga(conn, order).status is Status.COMPLETED
    assert (available(conn, "SKU-PHONE"), available(conn, "SKU-CASE")) == (4, 48)  # once
    for fake in fakes.values():
        assert len(fake.calls) == len(set(fake.calls))  # each action handled once
    replies = conn.execute(
        "select count(*) from processed_messages where consumer = 'orchestrator'"
    ).fetchone()[0]
    assert replies == 6


def test_duplicate_release_gives_stock_back_once(conn):
    bus, _ = services(payment={"authorize_payment": [Outcome.FAILED]})
    bus.duplicate = lambda message: message.payload.get("action") == "release_stock"
    store.create_order(conn, "idem-0016", PHONE)
    bus.run(conn)
    assert (available(conn, "SKU-PHONE"), available(conn, "SKU-CASE")) == (5, 50)


def test_relay_failure_loses_nothing(conn):
    store.create_order(conn, "idem-0017", PHONE)

    def broken(message):
        raise ConnectionError("broker down")

    with pytest.raises(ConnectionError):
        store.relay_once(conn, broken)
    sent = []
    assert store.relay_once(conn, sent.append) == 1  # still there, sent on the next round
    assert store.relay_once(conn, sent.append) == 0  # and only once


def test_stock_is_conserved_across_many_orders(conn):
    """Whatever happens to each order, units are never created or lost."""
    outcomes = [{}, {"payment": {"authorize_payment": [Outcome.FAILED]}},
                {"payment": {"capture_payment": [Outcome.FAILED]}},
                {"fulfillment": {"issue_invoice": [Outcome.FAILED]}}]  # fmt: skip
    for n in range(12):
        bus, _ = services(**outcomes[n % len(outcomes)])
        bus.duplicate = lambda message, n=n: n % 3 == 0
        store.create_order(conn, f"idem-many-{n:02d}", OrderRequest(
            f"cust_{n:03d}", (Item("SKU-CASE", 1 + n % 3),), "pm_card_visa"))  # fmt: skip
        bus.run(conn)
    held = conn.execute(
        "select coalesce(sum(quantity), 0) from reservations where sku = 'SKU-CASE'"
        " and not released"
    ).fetchone()[0]
    assert available(conn, "SKU-CASE") + held == 50
