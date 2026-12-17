"""Postgres side of the saga: orders, saga state, outbox and inbox.

Every change of state and the messages it causes are written in **one transaction**
(transactional outbox): there is no moment when the state says "authorize" but the command
was never recorded, or the other way round. A relay publishes the outbox later, at least
once; consumers drop repeats through the inbox (`processed_messages`).
"""

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files

from psycopg import Connection
from psycopg.types.json import Jsonb

from payments import saga
from payments.saga import Command, Decision, Reply, Saga, Step, Undo

ORCHESTRATOR = "orchestrator"
REPLIES = "saga.replies"
# Topic per service; the order id is always the key, so one order's messages stay in order.
COMMAND_TOPIC: dict[Step | Undo, str] = {
    Step.STOCK: "saga.stock.commands",
    Undo.RELEASE_STOCK: "saga.stock.commands",
    Step.AUTHORIZE: "saga.payment.commands",
    Step.CAPTURE: "saga.payment.commands",
    Undo.CANCEL_AUTHORIZATION: "saga.payment.commands",
    Step.INVOICE: "saga.fulfillment.commands",
    Step.LABEL: "saga.fulfillment.commands",
    Step.NOTICE: "saga.notice.commands",
}
MAX_ITEMS = 20
MAX_QUANTITY = 10


class IdempotencyConflict(Exception):
    """The Idempotency-Key was already used for a different request."""


class InvalidOrder(ValueError):
    pass


@dataclass(frozen=True)
class Item:
    sku: str
    quantity: int


@dataclass(frozen=True)
class OrderRequest:
    customer_ref: str
    items: tuple[Item, ...]
    payment_method: str
    currency: str = "brl"

    def digest(self) -> str:
        body = {"customer_ref": self.customer_ref, "payment_method": self.payment_method,
                "currency": self.currency,
                "items": sorted([i.sku, i.quantity] for i in self.items)}  # fmt: skip
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Created:
    order_id: str
    amount_cents: int
    replayed: bool  # True: the same request with the same key was already accepted


@dataclass(frozen=True)
class OutboxMessage:
    id: int
    message_id: str
    topic: str
    key: str
    payload: dict


def migrate(conn: Connection) -> None:
    with conn.transaction():
        conn.execute(files("payments").joinpath("schema.sql").read_text())


def create_order(conn: Connection, idempotency_key: str, request: OrderRequest) -> Created:
    """Accept an order and start its saga, once per Idempotency-Key."""
    _validate(request)
    with conn.transaction():
        # Serialize concurrent requests with the same key; the unique index is the backstop.
        conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (idempotency_key,))
        row = conn.execute(
            "select order_id, request_hash, amount_cents from orders where idempotency_key = %s",
            (idempotency_key,),
        ).fetchone()
        if row:
            if row[1] != request.digest():
                raise IdempotencyConflict(idempotency_key)
            return Created(row[0], row[2], replayed=True)

        amount = _amount(conn, request.items)
        order_id = f"ord_{uuid.uuid4().hex[:16]}"
        conn.execute(
            "insert into orders (order_id, idempotency_key, request_hash, customer_ref, items,"
            " amount_cents, currency, payment_method) values (%s, %s, %s, %s, %s, %s, %s, %s)",
            (order_id, idempotency_key, request.digest(), request.customer_ref,
             Jsonb([{"sku": i.sku, "quantity": i.quantity} for i in request.items]),
             amount, request.currency, request.payment_method),
        )  # fmt: skip
        state, first = saga.start(order_id)
        conn.execute(
            "insert into sagas (order_id, state, version) values (%s, %s, 1)",
            (order_id, Jsonb(state.to_dict())),
        )
        _emit(conn, first)
    return Created(order_id, amount, replayed=False)


def handle_reply(conn: Connection, reply: Reply) -> Decision | None:
    """Apply one reply to its saga. None: this reply was already processed (a redelivery)."""
    with conn.transaction():
        if not _first_time(conn, ORCHESTRATOR, reply.id):
            return None
        current, version = _load(conn, reply.order_id)
        decision = saga.decide(current, reply)
        if decision.accepted:
            _save(conn, decision, version)
        return decision


def retry(conn: Connection, order_id: str) -> Decision:
    """Resend a step that needs attention (the operator's "retry" after a fix)."""
    with conn.transaction():
        current, version = _load(conn, order_id)
        decision = saga.retry(current)
        if decision.accepted:
            _save(conn, decision, version)
        return decision


def get_saga(conn: Connection, order_id: str) -> Saga:
    row = conn.execute("select state from sagas where order_id = %s", (order_id,)).fetchone()
    if row is None:
        raise KeyError(order_id)
    return Saga.from_dict(row[0])


def relay_once(conn: Connection, publish: Callable[[OutboxMessage], None], limit: int = 100) -> int:
    """Publish a batch of unsent outbox rows one by one (see `relay_batch`)."""

    def each(rows: list[OutboxMessage]) -> None:
        for row in rows:
            publish(row)

    return relay_batch(conn, each, limit)


def relay_batch(
    conn: Connection, publish_all: Callable[[list[OutboxMessage]], None], limit: int = 100
) -> int:
    """Publish a batch of unsent outbox rows, oldest first, and mark them sent.

    `FOR UPDATE SKIP LOCKED` lets several relays run without sending a row twice at the same
    time. If `publish_all` raises, the transaction rolls back and the rows go out on the next
    call: at least once, never lost; consumers drop the repeats.
    """
    with conn.transaction():
        rows = [
            OutboxMessage(*row)
            for row in conn.execute(
                "select id, message_id, topic, key, payload from outbox"
                " where published_at is null order by id limit %s for update skip locked",
                (limit,),
            ).fetchall()
        ]
        if rows:
            publish_all(rows)
            conn.execute(
                "update outbox set published_at = now() where id = any(%s)",
                ([row.id for row in rows],),
            )
        return len(rows)


def claim(conn: Connection, consumer: str, message_id: str) -> bool:
    """Inbox: True the first time `consumer` sees `message_id`, in the caller's transaction.
    Claim before any side effect, so two concurrent deliveries cannot both act."""
    return _first_time(conn, consumer, message_id)


def queue_reply(conn: Connection, reply: Reply) -> None:
    _outbox(conn, reply.id, REPLIES, reply.order_id, reply_payload(reply))


def emit_reply(conn: Connection, consumer: str, command_id: str, reply: Reply) -> bool:
    """`claim` and `queue_reply` together, for a service whose work has no side effect in
    this database. False: the command was handled before; send nothing again."""
    if not claim(conn, consumer, command_id):
        return False
    queue_reply(conn, reply)
    return True


def command_payload(conn: Connection, command: Command) -> dict:
    order = conn.execute(
        "select customer_ref, items, amount_cents, currency, payment_method from orders"
        " where order_id = %s",
        (command.order_id,),
    ).fetchone()
    assert order is not None, command.order_id
    return {
        "command_id": command.id,
        "idempotency_key": command.idempotency_key,
        "order_id": command.order_id,
        "action": command.action.value,
        "order": {
            "customer_ref": order[0],
            "items": order[1],
            "amount_cents": order[2],
            "currency": order[3],
            "payment_method": order[4],
        },  # fmt: skip
    }


def reply_payload(reply: Reply) -> dict:
    return {"order_id": reply.order_id, "command_id": reply.command_id,
            "outcome": reply.outcome.value, "reason": reply.reason, "data": reply.data}  # fmt: skip


def reply_from_payload(payload: dict) -> Reply:
    return Reply(payload["order_id"], payload["command_id"], saga.Outcome(payload["outcome"]),
                 payload["reason"], payload["data"])  # fmt: skip


def _validate(request: OrderRequest) -> None:
    if not request.items or len(request.items) > MAX_ITEMS:
        raise InvalidOrder(f"between 1 and {MAX_ITEMS} items")
    if len({i.sku for i in request.items}) != len(request.items):
        raise InvalidOrder("each sku once")
    if any(not 1 <= i.quantity <= MAX_QUANTITY for i in request.items):
        raise InvalidOrder(f"quantity between 1 and {MAX_QUANTITY}")
    if request.currency != "brl":
        raise InvalidOrder("currency must be brl")


def _amount(conn: Connection, items: tuple[Item, ...]) -> int:
    prices = dict(
        conn.execute(
            "select sku, price_cents from inventory where sku = any(%s)", ([i.sku for i in items],)
        ).fetchall()
    )
    unknown = sorted({i.sku for i in items} - prices.keys())
    if unknown:
        raise InvalidOrder(f"unknown sku: {', '.join(unknown)}")
    return sum(prices[i.sku] * i.quantity for i in items)


def _first_time(conn: Connection, consumer: str, message_id: str) -> bool:
    return (
        conn.execute(
            "insert into processed_messages (consumer, message_id) values (%s, %s)"
            " on conflict do nothing returning message_id",
            (consumer, message_id),
        ).fetchone()
        is not None
    )


def _load(conn: Connection, order_id: str) -> tuple[Saga, int]:
    row = conn.execute(
        "select state, version from sagas where order_id = %s for update", (order_id,)
    ).fetchone()
    if row is None:
        raise KeyError(order_id)
    return Saga.from_dict(row[0]), row[1]


def _save(conn: Connection, decision: Decision, version: int) -> None:
    updated = conn.execute(
        "update sagas set state = %s, version = version + 1, updated_at = now()"
        " where order_id = %s and version = %s",
        (Jsonb(decision.saga.to_dict()), decision.saga.order_id, version),
    ).rowcount
    if updated != 1:  # cannot happen under the row lock; fail loudly if it ever does
        raise RuntimeError(f"saga {decision.saga.order_id} changed concurrently")
    for command in decision.commands:
        _emit(conn, command)


def _emit(conn: Connection, command: Command) -> None:
    payload = command_payload(conn, command)
    _outbox(conn, command.id, COMMAND_TOPIC[command.action], command.order_id, payload)


def _outbox(conn: Connection, message_id: str, topic: str, key: str, payload: dict) -> None:
    conn.execute(
        "insert into outbox (message_id, topic, key, payload) values (%s, %s, %s, %s)"
        " on conflict (message_id) do nothing",
        (message_id, topic, key, Jsonb(payload)),
    )
