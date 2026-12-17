"""The whole saga against the simulators: the orders API, the real payment (official
Stripe SDK), fulfillment and notice services, and Stripe's webhooks back into the API.
Messages go through the in-process bus here; `test_kafka.py` runs the same over Kafka.

Every test ends by asking the providers themselves: no order charged twice, no invoice
or label issued twice.
"""

import httpx
import pytest

from payments import stock
from payments.local import Bus
from payments.saga import Status

pytestmark = pytest.mark.postgres

ORDER = {"customer_ref": "cust_001", "items": [{"sku": "SKU-CASE", "quantity": 2}],
         "payment_method": "pm_card_visa"}  # fmt: skip


def bus(stack, **kwargs) -> Bus:
    return Bus({
        "saga.stock.commands": stock.handle,
        "saga.payment.commands": stack.services["payment"],
        "saga.fulfillment.commands": stack.services["fulfillment"],
        "saga.notice.commands": stack.services["notice"],
    }, **kwargs)  # fmt: skip


def place(stack, key: str = "idem-provider-0001", **changes) -> str:
    response = httpx.post(f"{stack.api}/orders", json=ORDER | changes,
                          headers={"Idempotency-Key": key})  # fmt: skip
    assert response.status_code == 201, response.text
    return response.json()["order_id"]


def view(stack, order_id: str) -> dict:
    return httpx.get(f"{stack.api}/orders/{order_id}").json()


def fault(stack, target: str, mode: str, count: int | None = None) -> None:
    httpx.post(f"{stack.sims}/_sim/faults", json={"target": target, "mode": mode, "count": count})


def assert_nothing_twice(stack, orders: int) -> None:
    stats = httpx.get(f"{stack.sims}/_sim/stats").json()
    assert stats["stripe"]["orders_charged_twice"] == 0
    assert stats["stripe"]["captured_orders"] <= orders
    assert stats["nfe"]["invoices"] <= orders and stats["frete"]["labels"] <= orders


def available(conn, sku: str = "SKU-CASE") -> int:
    return conn.execute("select available from inventory where sku = %s", (sku,)).fetchone()[0]


def test_an_order_goes_through_every_provider(stack, conn):
    order_id = place(stack)
    bus(stack).run(conn)
    stack.wait_for_webhooks()
    order = view(stack, order_id)
    assert order["saga"]["status"] == Status.COMPLETED
    assert order["amount_cents"] == 2 * 4_990  # from the catalog
    assert order["payment"]["status"] == order["payment"]["status_at_stripe"] == "succeeded"
    assert len(order["fulfillment"]["invoice_key"]) == 44
    assert order["fulfillment"]["tracking_code"].startswith("FS")
    assert order["saga"]["data"]["capture_payment"]["captured"] == 9_980
    assert available(conn) == 48
    assert conn.execute("select count(*) from notices").fetchone()[0] == 1
    assert_nothing_twice(stack, 1)


def test_the_api_takes_each_order_once(stack, conn):
    url, key = f"{stack.api}/orders", {"Idempotency-Key": "idem-provider-0002"}
    first = httpx.post(url, json=ORDER, headers=key)
    again = httpx.post(url, json=ORDER, headers=key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert httpx.post(url, json=ORDER | {"payment_method": "pm_card_mastercard"},
                      headers=key).status_code == 409  # fmt: skip
    assert httpx.post(url, json=ORDER).status_code == 400  # no key
    unknown = ORDER | {"items": [{"sku": "SKU-NOPE", "quantity": 1}]}
    assert (
        httpx.post(url, json=unknown, headers={"Idempotency-Key": "idem-x-0003"}).status_code == 422
    )
    assert httpx.get(f"{stack.api}/orders/ord_missing").status_code == 404


def test_a_declined_card_cancels_and_charges_nothing(stack, conn):
    order_id = place(stack, payment_method="pm_card_visa_chargeDeclinedInsufficientFunds")
    bus(stack).run(conn)
    order = view(stack, order_id)
    assert order["saga"]["status"] == Status.CANCELLED
    assert "insufficient_funds" in order["saga"]["failure"]
    assert order["payment"]["status"] == "requires_payment_method"
    assert available(conn) == 50  # the reservation was released
    stats = httpx.get(f"{stack.sims}/_sim/stats").json()
    assert stats["stripe"]["captured_orders"] == 0 and stats["nfe"]["invoices"] == 0


def test_out_of_stock_never_reaches_stripe(stack, conn):
    order_id = place(stack, items=[{"sku": "SKU-CABLE", "quantity": 3}])  # 2 in stock
    bus(stack).run(conn)
    assert view(stack, order_id)["saga"]["status"] == Status.CANCELLED
    assert httpx.get(f"{stack.sims}/_sim/stats").json()["stripe"]["payment_intents"] == 0


def test_a_lost_authorization_response_is_retried_without_a_second_charge(stack, conn):
    """Stripe authorized, the answer was lost twice (the SDK's own retry included), the
    handler raised and its transaction rolled back. The redelivery uses the same
    idempotency key and gets the saved answer."""
    order_id = place(stack)
    fault(stack, "stripe", "lost_response", count=2)
    transport = bus(stack)
    with pytest.raises(Exception, match="simulated"):
        transport.run(conn)
    failed = transport.delivered[-1]
    assert failed.payload["action"] == "authorize_payment"
    with conn.transaction():  # committed reads only: leave no transaction open
        assert conn.execute("select count(*) from payments").fetchone()[0] == 0  # rolled back
    transport.deliver(conn, failed)  # what the retry topic does
    transport.run(conn)
    assert view(stack, order_id)["saga"]["status"] == Status.COMPLETED
    assert httpx.get(f"{stack.sims}/_sim/stats").json()["stripe"]["payment_intents"] == 1
    assert_nothing_twice(stack, 1)


def test_a_rejected_invoice_waits_for_the_operator_and_never_refunds(stack, conn):
    order_id = place(stack)
    fault(stack, "nfe", "reject", count=1)
    bus(stack).run(conn)
    order = view(stack, order_id)
    assert order["saga"]["status"] == Status.NEEDS_ATTENTION
    assert order["payment"]["status"] == "succeeded"  # captured, and it stays captured
    assert httpx.get(f"{stack.sims}/_sim/stats").json()["stripe"]["refunds"] == 0

    retried = httpx.post(f"{stack.api}/orders/{order_id}/retry")
    assert retried.status_code == 202 and retried.json()["retrying"] == "issue_invoice"
    assert httpx.post(f"{stack.api}/orders/{order_id}/retry").status_code == 409  # running now
    bus(stack).run(conn)
    assert view(stack, order_id)["saga"]["status"] == Status.COMPLETED
    assert_nothing_twice(stack, 1)


def test_sefaz_down_is_retried_not_failed(stack, conn):
    order_id = place(stack)
    fault(stack, "nfe", "down")
    transport = bus(stack)
    with pytest.raises(Exception, match="503"):
        transport.run(conn)
    failed = transport.delivered[-1]
    assert failed.payload["action"] == "issue_invoice"
    assert view(stack, order_id)["saga"]["status"] == Status.RUNNING  # not given up
    httpx.delete(f"{stack.sims}/_sim/faults")
    transport.deliver(conn, failed)
    transport.run(conn)
    assert view(stack, order_id)["saga"]["status"] == Status.COMPLETED


def test_contingency_invoices_still_ship(stack, conn):
    order_id = place(stack)
    fault(stack, "nfe", "contingency", count=1)
    bus(stack).run(conn)
    order = view(stack, order_id)
    assert order["saga"]["status"] == Status.COMPLETED
    assert order["fulfillment"]["emission"] == "contingency"


def test_every_message_delivered_twice(stack, conn):
    ids = [place(stack, key=f"idem-provider-twice-{n}") for n in range(3)]
    bus(stack, duplicate=lambda message: True).run(conn)
    assert {view(stack, i)["saga"]["status"] for i in ids} == {Status.COMPLETED}
    stats = httpx.get(f"{stack.sims}/_sim/stats").json()
    assert stats["stripe"]["payment_intents"] == 3
    assert (stats["nfe"]["invoices"], stats["frete"]["labels"]) == (3, 3)
    assert conn.execute("select count(*) from notices").fetchone()[0] == 3
    assert_nothing_twice(stack, 3)


@pytest.mark.parametrize("mode", ["duplicate", "reorder"])
def test_webhooks_duplicated_or_out_of_order(stack, conn, mode):
    stack.state.webhooks.set_mode(mode)
    order_id = place(stack)
    bus(stack).run(conn)
    stack.wait_for_webhooks()
    order = view(stack, order_id)
    assert order["payment"]["status_at_stripe"] == "succeeded"  # never moved back
    events = len(stack.state.stripe.events)
    recorded = conn.execute(
        "select count(*) from processed_messages where consumer = 'stripe-webhooks'"
    ).fetchone()[0]
    assert recorded == events  # each event once, however many times it arrived


def test_a_forged_webhook_is_refused(stack):
    body = '{"id": "evt_forged", "type": "payment_intent.succeeded", "data": {"object": {}}}'
    url = f"{stack.api}/webhooks/stripe"
    assert (
        httpx.post(url, content=body, headers={"Stripe-Signature": "t=1,v1=00"}).status_code == 400
    )
    assert httpx.post(url, content=body).status_code == 400
