"""The saga table as one test: a definitive failure at each of the 6 steps, through the
real payment (official Stripe SDK), fulfillment and notice services and the simulators.

Before the capture (the point of no return) a failure compensates: nothing charged, the
authorization canceled, the stock back. From the capture on, it never compensates: the
customer stays charged, nothing is refunded, and the saga waits for an operator to retry
the step that failed. Every row ends by asking Stripe itself: no refund, nobody charged
twice.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
import pytest

from payments import stock
from payments.local import Bus
from payments.saga import Outcome, Reply, Status
from payments.store import claim, queue_reply

pytestmark = pytest.mark.postgres

ORDER = {"customer_ref": "cust_table", "items": [{"sku": "SKU-CASE", "quantity": 2}],
         "payment_method": "pm_card_visa"}  # fmt: skip
CASES_IN_STOCK = 50


def refusing_notice(conn, command: dict) -> None:
    """A notice provider that refuses (the demo's notice is a log line, which cannot)."""
    with conn.transaction():
        if claim(conn, "notice", command["command_id"]):
            queue_reply(conn, Reply(command["order_id"], command["command_id"], Outcome.FAILED,
                                    "the customer's address bounced (scripted)"))  # fmt: skip


@dataclass
class Row:
    step: str
    status: Status
    charged: bool
    order: dict = field(default_factory=dict)  # changes to ORDER
    fault: tuple[str, str] | None = None  # (simulator, mode) for the next write
    expire_before_capture: bool = False
    notice: Callable | None = None
    compensations: tuple[str, ...] = ()  # in the order they run

    @property
    def id(self) -> str:
        return self.step


TABLE = [
    Row("reserve_stock", Status.CANCELLED, charged=False,
        order={"items": [{"sku": "SKU-CABLE", "quantity": 3}]}),  # 2 in stock
    Row("authorize_payment", Status.CANCELLED, charged=False,
        order={"payment_method": "pm_card_visa_chargeDeclined"}, compensations=("release_stock",)),
    Row("capture_payment", Status.CANCELLED, charged=False, expire_before_capture=True,
        compensations=("cancel_authorization", "release_stock")),
    Row("issue_invoice", Status.NEEDS_ATTENTION, charged=True, fault=("nfe", "reject")),
    Row("create_label", Status.NEEDS_ATTENTION, charged=True, fault=("frete", "reject")),
    Row("notify_customer", Status.NEEDS_ATTENTION, charged=True, notice=refusing_notice),
]  # fmt: skip


@pytest.mark.parametrize("row", TABLE, ids=lambda row: row.id)
def test_a_definitive_failure_at_each_step(row: Row, stack, conn):
    sims = stack.sims
    payment = stack.services["payment"]

    def pay(conn, command: dict) -> None:
        if row.expire_before_capture and command["action"] == "capture_payment":
            # Seven days pass between the authorization and the capture.
            assert httpx.post(f"{sims}/_sim/stripe/expire").json()["expired"] == 1
        payment(conn, command)

    if row.fault:
        httpx.post(f"{sims}/_sim/faults", json={"target": row.fault[0], "mode": row.fault[1],
                                               "count": 1})  # fmt: skip
    placed = httpx.post(f"{stack.api}/orders", json=ORDER | row.order,
                        headers={"Idempotency-Key": f"idem-table-{row.step}"})  # fmt: skip
    assert placed.status_code == 201, placed.text
    order_id = placed.json()["order_id"]
    Bus({
        "saga.stock.commands": stock.handle,
        "saga.payment.commands": pay,
        "saga.fulfillment.commands": stack.services["fulfillment"],
        "saga.notice.commands": row.notice or stack.services["notice"],
    }).run(conn)  # fmt: skip
    stack.wait_for_webhooks()

    saga = httpx.get(f"{stack.api}/orders/{order_id}").json()["saga"]
    stripe = httpx.get(f"{sims}/_sim/stats").json()["stripe"]
    assert saga["status"] == row.status, saga
    assert saga["failure"].startswith(row.step), saga["failure"]
    assert stripe["refunds"] == 0 and stripe["orders_charged_twice"] == 0
    assert stripe["captured_orders"] == (1 if row.charged else 0)
    units = conn.execute("select available from inventory where sku = 'SKU-CASE'").fetchone()[0]
    if row.status is Status.CANCELLED:
        assert saga["undone"] == list(row.compensations)  # in reverse order of the steps
        assert units == CASES_IN_STOCK  # the reservation, if any, came back
        if row.step != "reserve_stock":
            assert stripe["by_status"] in ({"canceled": 1}, {"requires_payment_method": 1})
    else:
        assert saga["undone"] == [] and saga["in_flight"] == row.step  # waits for a retry
        assert units == CASES_IN_STOCK - 2  # sold: the goods are the customer's
