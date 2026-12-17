"""Stock service: reserve and release, idempotent, replies through its own outbox.

Reserving is all or nothing: every item is decremented with a conditional update
(`available >= quantity`), inside a savepoint; if one item is short, none is kept and the
reply is "out of stock". Releasing gives back only what this order still holds, so a
repeated release changes nothing.
"""

from psycopg import Connection

from payments.saga import Outcome, Reply, Step, Undo
from payments.store import claim, queue_reply

CONSUMER = "stock"


class OutOfStock(Exception):
    pass


def handle(conn: Connection, command: dict) -> None:
    """Process one command from `saga.stock.commands` and queue its reply."""
    with conn.transaction():
        if not claim(conn, CONSUMER, command["command_id"]):
            return  # a redelivery: the reply is already in the outbox
        action, order_id = command["action"], command["order_id"]
        if action == Step.STOCK:
            reply = _reserve(conn, order_id, command["command_id"], command["order"]["items"])
        elif action == Undo.RELEASE_STOCK:
            reply = _release(conn, order_id, command["command_id"])
        else:
            raise ValueError(f"stock cannot handle {action!r}")
        queue_reply(conn, reply)


def _reserve(conn: Connection, order_id: str, command_id: str, items: list[dict]) -> Reply:
    try:
        with conn.transaction():  # savepoint: all items or none
            for item in items:
                taken = conn.execute(
                    "update inventory set available = available - %s"
                    " where sku = %s and available >= %s",
                    (item["quantity"], item["sku"], item["quantity"]),
                ).rowcount
                if taken != 1:
                    raise OutOfStock(item["sku"])
                conn.execute(
                    "insert into reservations (order_id, sku, quantity) values (%s, %s, %s)",
                    (order_id, item["sku"], item["quantity"]),
                )
    except OutOfStock as short:
        return Reply(order_id, command_id, Outcome.FAILED, f"out of stock: {short}")
    return Reply(order_id, command_id, Outcome.OK)


def _release(conn: Connection, order_id: str, command_id: str) -> Reply:
    released = conn.execute(
        "update reservations set released = true where order_id = %s and not released"
        " returning sku, quantity",
        (order_id,),
    ).fetchall()
    for sku, quantity in released:
        conn.execute(
            "update inventory set available = available + %s where sku = %s", (quantity, sku)
        )
    return Reply(order_id, command_id, Outcome.OK, data={"released": len(released)})
