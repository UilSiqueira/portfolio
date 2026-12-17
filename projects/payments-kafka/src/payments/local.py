"""A synchronous, in-process stand-in for Kafka: relay the outbox, deliver, repeat.

Slice 1 runs the whole saga with it, so the state machine, the outbox and the inbox are
tested end to end before any broker exists. Slice 2 replaces it with real topics and
consumers; the services and the store do not change.

It can also misbehave on purpose, the way a real transport may: deliver a message twice,
or hold one back and deliver it after the rest.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from psycopg import Connection

from payments import store
from payments.saga import Outcome, Reply
from payments.store import OutboxMessage, emit_reply

Handler = Callable[[Connection, dict], None]


@dataclass
class Bus:
    handlers: dict[str, Handler]  # command topic -> service
    duplicate: Callable[[OutboxMessage], bool] = lambda message: False
    delivered: list[OutboxMessage] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)  # replies the saga did not accept

    def run(self, conn: Connection, max_rounds: int = 100) -> None:
        """Deliver until the outbox is empty."""
        for _ in range(max_rounds):
            batch: list[OutboxMessage] = []
            if not store.relay_once(conn, batch.append):
                return
            for message in batch:
                self.deliver(conn, message)
                if self.duplicate(message):
                    self.deliver(conn, message)
        raise RuntimeError("the saga did not settle")

    def deliver(self, conn: Connection, message: OutboxMessage) -> None:
        self.delivered.append(message)
        if message.topic == store.REPLIES:
            decision = store.handle_reply(conn, store.reply_from_payload(message.payload))
            if decision is not None and not decision.accepted:
                self.ignored.append(f"{message.message_id}: {decision.note}")
            return
        self.handlers[message.topic](conn, message.payload)


@dataclass
class ScriptedService:
    """A step service with outcomes set by the test: `{action: [outcome, ...]}`, one per
    attempt (the last repeats). Unlisted actions succeed. Stands in for the payment,
    fulfillment and notice services until slice 3 brings the simulators."""

    name: str
    outcomes: dict[str, list[Outcome]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)  # idempotency keys, in order

    def __call__(self, conn: Connection, command: dict) -> None:
        action = command["action"]
        attempt = sum(1 for key in self.calls if key == command["idempotency_key"])
        script = self.outcomes.get(action, [Outcome.OK])
        outcome = script[min(attempt, len(script) - 1)]
        with conn.transaction():
            reply = Reply(command["order_id"], command["command_id"], outcome,
                          reason="" if outcome is Outcome.OK else f"{action} scripted failure",
                          data={"ref": f"{self.name}:{command['idempotency_key']}"})  # fmt: skip
            if emit_reply(conn, self.name, command["command_id"], reply):
                self.calls.append(command["idempotency_key"])
