"""Payment service: authorize, capture and cancel through Stripe's official SDK.

Only the base URL decides whether it talks to `stripe-sim` or to Stripe. Every call sends
the command's idempotency key (`order:action`), so a retry of any kind (the SDK's, a Kafka
retry topic, a DLQ replay, the operator's) gets Stripe's saved answer instead of a second
charge.

How Stripe's answers become saga replies:
- a decline (402), or a request Stripe refuses for this order (400), is a definitive
  failure: the saga compensates (before the capture) or waits for an operator (after);
- a timeout, a dropped connection, 409, 429 or 5xx raises, and the message goes through
  the retry topics: the outcome is unknown, and only a retry with the same key can tell;
  after a few in a row the circuit breaker opens and the consumer pauses (`breaker.py`);
- a compensation (cancel) never replies "failed": it raises until it succeeds.

The command is claimed in the inbox before the call, inside one transaction with the
reply. If the call raises, the transaction rolls back, the claim with it, and the retry
starts clean. The transaction stays open during the call: the client timeout bounds it.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import stripe
from psycopg import Connection

from payments.breaker import Breakers
from payments.saga import Outcome, Reply, Step, Undo
from payments.store import claim, queue_reply

CONSUMER = "payment"
log = logging.getLogger(__name__)


def stripe_client(base_url: str, api_key: str, timeout: float = 5.0,
                  retries: int = 1) -> stripe.StripeClient:  # fmt: skip
    """The official client. `retries` are the SDK's own, with the same idempotency key."""
    return stripe.StripeClient(
        api_key,
        base_addresses={"api": base_url},
        max_network_retries=retries,
        http_client=stripe.HTTPXClient(timeout=timeout, allow_sync_methods=True),
    )


@dataclass
class PaymentService:
    stripe: stripe.StripeClient
    breakers: Breakers = field(default_factory=Breakers)  # shared with the workers

    def __call__(self, conn: Connection, command: dict) -> None:
        with conn.transaction():
            if not claim(conn, CONSUMER, command["command_id"]):
                return  # a redelivery: the reply is already in the outbox
            action = command["action"]
            if action == Step.AUTHORIZE:
                reply = self._authorize(conn, command)
            elif action == Step.CAPTURE:
                reply = self._capture(conn, command)
            elif action == Undo.CANCEL_AUTHORIZATION:
                reply = self._cancel(conn, command)
            else:
                raise ValueError(f"payment cannot handle {action!r}")
            queue_reply(conn, reply)

    def _authorize(self, conn: Connection, command: dict) -> Reply:
        order_id, order = command["order_id"], command["order"]
        params = {
            "amount": order["amount_cents"],
            "currency": order["currency"],
            "payment_method": order["payment_method"],
            "payment_method_types": ["card"],
            "confirm": True,
            "capture_method": "manual",  # authorize now, capture at the pivot
            "metadata": {"order_id": order_id},
        }
        try:
            intent = self._call(lambda: self.stripe.v1.payment_intents.create(
                params=params, options={"idempotency_key": command["idempotency_key"]}
            ))  # fmt: skip
        except stripe.CardError as declined:
            refused = declined.error.payment_intent if declined.error else None
            if refused:
                _record(conn, order_id, refused.id, refused.status, order["amount_cents"])
            reason = (declined.error.decline_code if declined.error else None) or declined.code
            return _failed(command, f"card declined: {reason}")
        except stripe.InvalidRequestError as refused:
            return _failed(command, f"refused by the provider: {refused.user_message or refused}")
        _record(conn, order_id, intent.id, intent.status, order["amount_cents"])
        if intent.status != "requires_capture":
            return _failed(command, f"not authorized: payment is {intent.status}")
        return _ok(command, {"payment_intent": intent.id})

    def _capture(self, conn: Connection, command: dict) -> Reply:
        order_id = command["order_id"]
        intent_id = _intent_id(conn, order_id)
        if intent_id is None:
            return _failed(command, "no authorization recorded for this order")
        try:
            intent = self._call(lambda: self.stripe.v1.payment_intents.capture(
                intent_id, options={"idempotency_key": command["idempotency_key"]}
            ))  # fmt: skip
        except stripe.InvalidRequestError as refused:
            if refused.code != "payment_intent_unexpected_state":
                return _failed(command, f"capture refused: {refused.user_message or refused}")
            intent = self._call(lambda: self.stripe.v1.payment_intents.retrieve(intent_id))
            if intent.status != "succeeded":  # e.g. the authorization expired or was canceled
                _record(conn, order_id, intent.id, intent.status, intent.amount)
                return _failed(command, f"cannot capture: payment is {intent.status}")
        _record(conn, order_id, intent.id, intent.status, intent.amount)
        return _ok(command, {"payment_intent": intent.id, "captured": intent.amount_received})

    def _cancel(self, conn: Connection, command: dict) -> Reply:
        order_id = command["order_id"]
        intent_id = _intent_id(conn, order_id)
        if intent_id is None:
            return _ok(command, {"canceled": None})  # nothing was authorized
        try:
            intent = self._call(lambda: self.stripe.v1.payment_intents.cancel(
                intent_id, params={"cancellation_reason": "abandoned"},
                options={"idempotency_key": command["idempotency_key"]},
            ))  # fmt: skip
        except stripe.InvalidRequestError as refused:
            if refused.code != "payment_intent_unexpected_state":
                raise
            intent = self._call(lambda: self.stripe.v1.payment_intents.retrieve(intent_id))
            if intent.status != "canceled":
                # Captured: the saga never compensates after the pivot, so this is a bug.
                raise RuntimeError(f"cannot cancel {intent_id}: it is {intent.status}") from None
        _record(conn, order_id, intent.id, intent.status, intent.amount)
        return _ok(command, {"canceled": intent.id})

    def _call(self, request: Callable[[], Any]) -> Any:
        with self.breakers.guard("stripe"):
            return request()


def _intent_id(conn: Connection, order_id: str) -> str | None:
    row = conn.execute("select intent_id from payments where order_id = %s", (order_id,)).fetchone()
    return row[0] if row else None


def _record(conn: Connection, order_id: str, intent_id: str, status: str, amount: int) -> None:
    conn.execute(
        "insert into payments (order_id, intent_id, status, amount_cents) values (%s, %s, %s, %s)"
        " on conflict (order_id) do update set status = excluded.status, updated_at = now()",
        (order_id, intent_id, status, amount),
    )


def _ok(command: dict, data: dict) -> Reply:
    return Reply(command["order_id"], command["command_id"], Outcome.OK, data=data)


def _failed(command: dict, reason: str) -> Reply:
    log.info("%s %s: %s", command["order_id"], command["action"], reason)
    return Reply(command["order_id"], command["command_id"], Outcome.FAILED, reason)
