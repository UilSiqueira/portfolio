"""Stripe webhooks: Stripe's own account of each PaymentIntent, kept for reconciliation.

The saga moves on the API's answers; webhooks are the second, independent source. They
arrive at least once and in any order, so:
- the inbox (`processed_messages`, by event id) drops duplicates;
- a status only moves forward (`RANK`), so an older event that arrives late cannot undo
  a newer one: `succeeded` is never followed by `requires_capture`.

The signature is checked before this runs (`api.py`, with the official SDK).
"""

from psycopg import Connection

from payments.store import claim

CONSUMER = "stripe-webhooks"
RANK = {  # PaymentIntent statuses, in the order they can happen
    "requires_payment_method": 0,
    "requires_confirmation": 1,
    "requires_action": 2,
    "processing": 3,
    "requires_capture": 4,
    "succeeded": 5,  # final
    "canceled": 5,  # final
}


def ingest(conn: Connection, event: dict) -> str:
    """Record one verified event: "recorded", "duplicate", "stale" or "ignored"."""
    with conn.transaction():
        if not claim(conn, CONSUMER, event["id"]):
            return "duplicate"
        intent = event.get("data", {}).get("object", {})
        if not event["type"].startswith("payment_intent.") or intent.get("status") not in RANK:
            return "ignored"
        moved = conn.execute(
            "insert into stripe_intents (intent_id, order_id, status, status_rank, last_event_id)"
            " values (%s, %s, %s, %s, %s) on conflict (intent_id) do update set"
            " status = excluded.status, status_rank = excluded.status_rank,"
            " last_event_id = excluded.last_event_id, updated_at = now()"
            " where stripe_intents.status_rank < excluded.status_rank",
            (intent["id"], (intent.get("metadata") or {}).get("order_id"), intent["status"],
             RANK[intent["status"]], event["id"]),
        ).rowcount  # fmt: skip
        return "recorded" if moved else "stale"
