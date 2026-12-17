"""Notice service: tells the customer the order is on its way, once.

The demo has no email provider and stores no address: the notice is a log line and a
row in `notices`, keyed by order, so a redelivery never notifies twice.
"""

import logging

from psycopg import Connection

from payments.saga import Outcome, Reply, Step
from payments.store import claim, queue_reply

CONSUMER = "notice"
log = logging.getLogger(__name__)


def handle(conn: Connection, command: dict) -> None:
    if command["action"] != Step.NOTICE:
        raise ValueError(f"notice cannot handle {command['action']!r}")
    with conn.transaction():
        if not claim(conn, CONSUMER, command["command_id"]):
            return
        sent = conn.execute(
            "insert into notices (order_id, channel) values (%s, 'log')"
            " on conflict (order_id) do nothing returning order_id",
            (command["order_id"],),
        ).fetchone()
        if sent:
            log.info("notice: order %s is on its way", command["order_id"])
        queue_reply(conn, Reply(command["order_id"], command["command_id"], Outcome.OK))
