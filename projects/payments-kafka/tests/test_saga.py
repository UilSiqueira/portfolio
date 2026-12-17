"""The state machine alone: every path, then random runs checked against the invariants."""

import random

import pytest

from payments import saga
from payments.saga import (
    COMPENSATION,
    FORWARD,
    Command,
    Outcome,
    Reply,
    Saga,
    Status,
    Step,
    Undo,
)

ORDER = "ord_1"


def reply_to(command: Command, outcome: Outcome = Outcome.OK, reason: str = "") -> Reply:
    return Reply(command.order_id, command.id, outcome, reason)


def run(outcomes: dict[str, Outcome]) -> tuple[Saga, list[Command]]:
    """Answer every command with its scripted outcome (OK by default) until it settles."""
    state, first = saga.start(ORDER)
    sent, queue = [first], [first]
    while queue:
        command = queue.pop(0)
        decision = saga.decide(state, reply_to(command, outcomes.get(command.action, Outcome.OK)))
        assert decision.accepted, decision.note
        state = decision.saga
        sent += decision.commands
        queue += decision.commands
    return state, sent


def actions(commands: list[Command]) -> list[str]:
    return [c.action.value for c in commands]


def test_happy_path_runs_six_steps_in_order():
    state, sent = run({})
    assert state.status is Status.COMPLETED and state.in_flight is None
    assert actions(sent) == [s.value for s in FORWARD]
    assert state.done == FORWARD


def test_out_of_stock_cancels_with_nothing_to_undo():
    state, sent = run({Step.STOCK: Outcome.FAILED})
    assert state.status is Status.CANCELLED
    assert actions(sent) == ["reserve_stock"]


def test_declined_card_releases_the_stock():
    state, sent = run({Step.AUTHORIZE: Outcome.FAILED})
    assert state.status is Status.CANCELLED
    assert actions(sent) == ["reserve_stock", "authorize_payment", "release_stock"]


def test_capture_failure_undoes_in_reverse_order():
    state, sent = run({Step.CAPTURE: Outcome.FAILED})
    assert state.status is Status.CANCELLED
    assert actions(sent)[-2:] == ["cancel_authorization", "release_stock"]
    assert not state.captured


@pytest.mark.parametrize("step", [Step.INVOICE, Step.LABEL, Step.NOTICE])
def test_after_the_pivot_a_failure_never_compensates(step):
    state, sent = run({step: Outcome.FAILED})
    assert state.status is Status.NEEDS_ATTENTION and state.in_flight is step
    assert state.captured
    assert not {"cancel_authorization", "release_stock"} & set(actions(sent))


def test_retry_after_attention_is_a_new_attempt_with_the_same_key():
    state, _ = run({Step.INVOICE: Outcome.FAILED})
    decision = saga.retry(state)
    (command,) = decision.commands
    assert command.attempt == 2 and command.id.endswith("#2")
    assert command.idempotency_key == f"{ORDER}:issue_invoice"
    late = Reply(ORDER, f"{ORDER}:issue_invoice#1", Outcome.OK)  # the old attempt, late
    assert not saga.decide(decision.saga, late).accepted
    moved = saga.decide(decision.saga, reply_to(command))
    assert moved.saga.in_flight is Step.LABEL and moved.saga.attempt == 1


def test_retry_only_when_attention_is_needed():
    state, first = saga.start(ORDER)
    assert not saga.retry(state).accepted


def test_duplicate_and_foreign_replies_change_nothing():
    state, first = saga.start(ORDER)
    moved = saga.decide(state, reply_to(first)).saga
    for stray in (
        reply_to(first),  # the same reply again
        Reply(ORDER, f"{ORDER}:capture_payment#1", Outcome.OK),  # a step not yet sent
        Reply("ord_2", "ord_2:authorize_payment#1", Outcome.OK),  # another order
    ):
        decision = saga.decide(moved, stray)
        assert not decision.accepted and decision.saga == moved and not decision.commands


def test_a_settled_saga_ignores_everything():
    state, _ = run({})
    assert not saga.decide(state, Reply(ORDER, f"{ORDER}:notify_customer#1", Outcome.OK)).accepted


def test_a_failed_compensation_waits_for_its_retry():
    state, first = saga.start(ORDER)
    state = saga.decide(state, reply_to(first)).saga
    declined = saga.decide(state, reply_to(saga.current_command(state), Outcome.FAILED))
    (release,) = declined.commands
    stuck = saga.decide(declined.saga, reply_to(release, Outcome.FAILED))
    assert not stuck.accepted and stuck.saga.status is Status.COMPENSATING
    assert saga.decide(declined.saga, reply_to(release)).saga.status is Status.CANCELLED


def test_round_trip_through_json():
    state, _ = run({Step.LABEL: Outcome.FAILED})
    assert Saga.from_dict(state.to_dict()) == state


def check_invariants(state: Saga, sent: list[Command]) -> None:
    names = actions(sent)
    captured_at = names.index("capture_payment") if "capture_payment" in names else None
    if state.captured:
        after = names[captured_at:]
        assert not {"cancel_authorization", "release_stock"} & set(after), names
        assert state.status in (Status.RUNNING, Status.NEEDS_ATTENTION, Status.COMPLETED)
    if state.status is Status.CANCELLED:
        assert not state.captured
        for step in state.done:
            if step in COMPENSATION:
                assert COMPENSATION[step] in state.undone, (step, state.undone)
    if state.status is Status.COMPLETED:
        assert state.done == FORWARD
    # One idempotency key per action: a retry reuses it, so a provider never acts twice.
    keys = {c.idempotency_key for c in sent}
    assert len(keys) == len(set(names))
    assert names.count("capture_payment") <= 1 + sum(c.attempt > 1 for c in sent)


@pytest.mark.parametrize("seed", range(300))
def test_random_runs_keep_the_invariants(seed):
    """Random outcomes, duplicated and stale replies, operator retries."""
    rng = random.Random(seed)
    state, first = saga.start(ORDER)
    sent, queue, answered = [first], [first], []
    for _ in range(200):
        if not queue:
            if state.status is Status.NEEDS_ATTENTION and rng.random() < 0.7:
                decision = saga.retry(state)
                state, queue = decision.saga, list(decision.commands)
                sent += decision.commands
                continue
            break
        command = queue.pop(0)
        compensation = isinstance(command.action, Undo)
        outcome = Outcome.FAILED if rng.random() < (0.3 if compensation else 0.2) else Outcome.OK
        reply = reply_to(command, outcome)
        answered.append(reply)
        decision = saga.decide(state, reply)
        state = decision.saga
        sent += decision.commands
        queue += decision.commands
        if decision.accepted is False and compensation:
            queue.append(command)  # the transport retries a failed compensation
        if rng.random() < 0.3:  # a duplicate or stale reply arrives
            old = rng.choice(answered)
            in_flight = saga.current_command(state).id if state.in_flight else None
            stale = saga.decide(state, old)
            if old.command_id != in_flight:
                assert not stale.accepted and stale.saga == state and not stale.commands
            elif stale.accepted:  # a redelivered failure of a requeued compensation, say
                state = stale.saga
                sent += stale.commands
                queue += stale.commands
        check_invariants(state, sent)
    check_invariants(state, sent)
