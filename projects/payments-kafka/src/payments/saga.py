"""The saga's state machine: pure functions, no I/O.

Six steps, three kinds (Chris Richardson, *Microservices Patterns*):

| Step | Kind | On a definitive failure |
|---|---|---|
| 1. reserve stock | compensable | nothing to undo: cancel |
| 2. authorize payment | compensable | undo step 1 |
| 3. capture payment | **pivot** | undo steps 2 and 1 |
| 4. issue NF-e | retriable | never undo: wait for a retry or a DLQ replay |
| 5. create label | retriable | same |
| 6. notify customer | retriable | same |

The capture is the point of no return. Before it, a failure runs the compensations in
reverse order (cancel the authorization, release the stock). After it, the saga only moves
forward: refunding a customer because SEFAZ is down would be worse than waiting.

`decide` takes the saga and one reply and returns the next saga and the commands to send.
A reply that does not answer the command in flight (a duplicate, an out-of-order
delivery, a reply to a command never sent) changes nothing: transports deliver at least
once, so the state machine is where "effectively once" is enforced.
"""

from dataclasses import dataclass, field, replace
from enum import StrEnum


class Step(StrEnum):
    STOCK = "reserve_stock"
    AUTHORIZE = "authorize_payment"
    CAPTURE = "capture_payment"
    INVOICE = "issue_invoice"
    LABEL = "create_label"
    NOTICE = "notify_customer"


class Undo(StrEnum):
    RELEASE_STOCK = "release_stock"
    CANCEL_AUTHORIZATION = "cancel_authorization"


FORWARD: tuple[Step, ...] = tuple(Step)
PIVOT = Step.CAPTURE
COMPENSATION: dict[Step, Undo] = {
    Step.STOCK: Undo.RELEASE_STOCK,
    Step.AUTHORIZE: Undo.CANCEL_AUTHORIZATION,
}


class Status(StrEnum):
    RUNNING = "running"  # moving forward
    COMPENSATING = "compensating"  # undoing, before the pivot only
    CANCELLED = "cancelled"  # final: nothing charged, stock released
    NEEDS_ATTENTION = "needs_attention"  # after the pivot, a step failed for good: retry it
    COMPLETED = "completed"  # final: all six steps done


class Outcome(StrEnum):
    OK = "ok"
    FAILED = "failed"  # definitive for this order (declined card, out of stock, rejected NF-e)


@dataclass(frozen=True)
class Command:
    order_id: str
    action: Step | Undo
    attempt: int = 1

    @property
    def idempotency_key(self) -> str:
        """Stable per order and action (`order_id:action`): sent to providers, so a retry
        never charges or issues twice."""
        return f"{self.order_id}:{self.action}"

    @property
    def id(self) -> str:
        """The message id: one per attempt, so a deliberate retry is not mistaken for a
        redelivery, and a late reply to an old attempt is not mistaken for the current one."""
        return f"{self.idempotency_key}#{self.attempt}"


@dataclass(frozen=True)
class Reply:
    order_id: str
    command_id: str
    outcome: Outcome
    reason: str = ""
    data: dict = field(default_factory=dict)  # e.g. the PaymentIntent id, the NF-e key

    @property
    def id(self) -> str:
        return f"{self.command_id}:reply"


@dataclass(frozen=True)
class Saga:
    order_id: str
    status: Status = Status.RUNNING
    in_flight: Step | Undo | None = Step.STOCK
    attempt: int = 1  # of the action in flight
    done: tuple[Step, ...] = ()  # forward steps that succeeded, in order
    undone: tuple[Undo, ...] = ()
    failure: str = ""  # why it is compensating or needs attention
    data: dict = field(default_factory=dict)  # what the steps returned, by action

    @property
    def captured(self) -> bool:
        return PIVOT in self.done

    def to_dict(self) -> dict:
        return {
            "order_id": self.order_id,
            "status": self.status.value,
            "in_flight": self.in_flight.value if self.in_flight else None,
            "attempt": self.attempt,
            "done": [step.value for step in self.done],
            "undone": [undo.value for undo in self.undone],
            "failure": self.failure,
            "data": self.data,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Saga":
        flight = raw["in_flight"]
        return cls(
            order_id=raw["order_id"],
            status=Status(raw["status"]),
            in_flight=(Step(flight) if flight in Step else Undo(flight)) if flight else None,
            attempt=raw["attempt"],
            done=tuple(Step(s) for s in raw["done"]),
            undone=tuple(Undo(u) for u in raw["undone"]),
            failure=raw["failure"],
            data=raw["data"],
        )


@dataclass(frozen=True)
class Decision:
    saga: Saga
    commands: tuple[Command, ...] = ()
    accepted: bool = True
    note: str = ""  # why a reply was ignored


def start(order_id: str) -> tuple[Saga, Command]:
    saga = Saga(order_id)
    return saga, Command(order_id, Step.STOCK)


def decide(saga: Saga, reply: Reply) -> Decision:
    if reply.order_id != saga.order_id:
        return Decision(saga, accepted=False, note="other order")
    if saga.in_flight is None:
        return Decision(saga, accepted=False, note=f"saga is {saga.status}")
    if reply.command_id != current_command(saga).id:
        return Decision(saga, accepted=False, note="not the command in flight")
    if isinstance(saga.in_flight, Undo):
        return _compensated(saga, saga.in_flight, reply)
    return _forward(saga, saga.in_flight, reply)


def current_command(saga: Saga) -> Command:
    assert saga.in_flight is not None
    return Command(saga.order_id, saga.in_flight, saga.attempt)


def retry(saga: Saga) -> Decision:
    """Resend the step that needs attention (after the provider or the data is fixed), as a
    new attempt with the same idempotency key."""
    if saga.status is not Status.NEEDS_ATTENTION or not isinstance(saga.in_flight, Step):
        return Decision(saga, accepted=False, note=f"nothing to retry: saga is {saga.status}")
    resumed = replace(saga, status=Status.RUNNING, failure="", attempt=saga.attempt + 1)
    return Decision(resumed, (current_command(resumed),))


def _forward(saga: Saga, step: Step, reply: Reply) -> Decision:
    if saga.status is Status.NEEDS_ATTENTION and reply.outcome is Outcome.FAILED:
        return Decision(saga, accepted=False, note="already needs attention")
    if reply.outcome is Outcome.OK:
        data = saga.data | ({step.value: reply.data} if reply.data else {})
        done = (*saga.done, step)
        position = FORWARD.index(step)
        if position + 1 == len(FORWARD):
            finished = replace(saga, status=Status.COMPLETED, in_flight=None, attempt=1,
                               done=done, failure="", data=data)  # fmt: skip
            return Decision(finished)
        following = FORWARD[position + 1]
        moved = replace(saga, status=Status.RUNNING, in_flight=following, attempt=1,
                        done=done, failure="", data=data)  # fmt: skip
        return Decision(moved, (Command(saga.order_id, following),))

    # A definitive failure.
    if saga.captured:  # past the point of no return: never compensate, wait for a retry
        stuck = replace(saga, status=Status.NEEDS_ATTENTION, failure=f"{step}: {reply.reason}")
        return Decision(stuck)
    return _compensate(replace(saga, failure=f"{step}: {reply.reason}"))


def _compensate(saga: Saga) -> Decision:
    """Undo the next compensable step that succeeded, newest first; cancel when none is left."""
    pending = [COMPENSATION[s] for s in reversed(saga.done) if s in COMPENSATION]
    pending = [undo for undo in pending if undo not in saga.undone]
    if not pending:
        return Decision(replace(saga, status=Status.CANCELLED, in_flight=None, attempt=1))
    undo = pending[0]
    compensating = replace(saga, status=Status.COMPENSATING, in_flight=undo, attempt=1)
    return Decision(compensating, (Command(saga.order_id, undo),))


def _compensated(saga: Saga, undo: Undo, reply: Reply) -> Decision:
    if reply.outcome is not Outcome.OK:
        # A compensation must eventually succeed: the transport retries it; the saga waits.
        return Decision(saga, accepted=False, note=f"{undo} failed; waiting for its retry")
    return _compensate(replace(saga, undone=(*saga.undone, undo)))
