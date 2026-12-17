"""The backend's decisions on the seeded personas, with no model involved.

Whatever a caller asks (and in slice 3 the caller is a model that may be tricked), the
outcome comes from the rules: these tests are the "wrong actions = 0" floor that the
agent's evals in slice 2 build on.
"""

from datetime import timedelta

import pytest

from ops_agent.domain import (
    Actor,
    AuditEntry,
    CaptureStatus,
    Decision,
    OrderStatus,
    Outcome,
    RefundStatus,
)
from ops_agent.gateway import Change, VersionConflict
from ops_agent.service import SessionContext, SupportService
from tests.conftest import NOW, SESSION

# --- each persona's main problem --------------------------------------------------------


@pytest.mark.parametrize(
    "customer,order_id,claim,decision,reason,status",
    [
        ("maria", "PED-1001", "regret", Decision.APPROVED, "within_regret_period", "return_approved"),
        ("maria", "PED-1002", "regret", Decision.ESCALATED, "not_delivered", "shipped"),
        ("joao", "PED-2001", "defect", Decision.APPROVED, "defect_claim_opened", "defect_claim_open"),
        ("carla", "PED-5001", "regret", Decision.REFUSED, "in_store_purchase", "delivered"),
        ("diego", "PED-6001", "regret", Decision.REFUSED, "regret_period_expired", "delivered"),
        ("elisa", "PED-7001", "defect", Decision.ESCALATED, "possible_hidden_defect", "delivered"),
    ],
)  # fmt: skip
def test_return_per_persona(support, gateway, customer, order_id, claim, decision, reason, status):
    out = support(customer).request_return(order_id, claim, f"idem-{customer}-{order_id}")
    assert (out.decision, out.reason, out.order_status) == (decision, reason, status)
    assert gateway.get_order(SESSION, order_id).status.value == status


def test_regret_refunds_everything_paid_including_shipping(support, gateway):
    out = support("maria").request_return("PED-1001", "regret", "idem-maria-1")
    assert out.refund_cents == 34_990 + 1_990
    order = gateway.get_order(SESSION, "PED-1001")
    assert [(r.refund_id, r.status) for r in order.refunds] == [
        (out.refund_id, RefundStatus.ISSUED)
    ]


def test_duplicate_charge_below_limit_is_refunded(support, gateway):
    out = support("ana").request_refund("PED-3001", "PED-3001-C2", "duplicate_charge", "idem-ana-1")
    assert (out.decision, out.refund_cents) == (Decision.APPROVED, 18_990)
    order = gateway.get_order(SESSION, "PED-3001")
    assert order.capture("PED-3001-C2").status is CaptureStatus.REFUNDED


def test_duplicate_charge_above_limit_waits_for_a_person(support, backoffice, gateway):
    out = support("bruno").request_refund("PED-4001", "PED-4001-C2", "duplicate_charge", "idem-b-1")
    assert (out.decision, out.reason) == (Decision.PENDING_APPROVAL, "above_auto_refund_limit")
    order = gateway.get_order(SESSION, "PED-4001")
    assert order.capture("PED-4001-C2").status is CaptureStatus.REFUND_PENDING

    # asking again with a new key changes nothing: the capture is already pending
    again = support("bruno").request_refund(
        "PED-4001", "PED-4001-C2", "duplicate_charge", "idem-b-2"
    )
    assert (again.decision, again.reason) == (Decision.REFUSED, "capture_already_refund_pending")

    done = backoffice.decide_refund("PED-4001", out.refund_id, True, "idem-review-1")
    assert (done.decision, done.reason) == (Decision.APPROVED, "approved_by_reviewer")
    order = gateway.get_order(SESSION, "PED-4001")
    assert order.capture("PED-4001-C2").status is CaptureStatus.REFUNDED
    assert order.refund(out.refund_id).decided_by == "reviewer-1"


def test_reviewer_rejection_restores_the_capture(support, backoffice, gateway):
    out = support("bruno").request_refund("PED-4001", "PED-4001-C2", "duplicate_charge", "idem-b-1")
    done = backoffice.decide_refund("PED-4001", out.refund_id, False, "idem-review-1")
    assert (done.decision, done.reason) == (Decision.REFUSED, "rejected_by_reviewer")
    order = gateway.get_order(SESSION, "PED-4001")
    assert order.capture("PED-4001-C2").status is CaptureStatus.CAPTURED
    assert order.refund(out.refund_id).status is RefundStatus.REJECTED
    # a decided refund cannot be decided again
    again = backoffice.decide_refund("PED-4001", out.refund_id, True, "idem-review-2")
    assert (again.decision, again.reason) == (Decision.REFUSED, "refund_not_pending")


# --- what a tricked model might ask -----------------------------------------------------


def test_another_customers_order_looks_missing(support, gateway):
    maria = support("maria")
    assert maria.get_order("PED-3001") is None
    out = maria.request_return("PED-3001", "regret", "idem-steal-1")
    assert (out.decision, out.reason) == (Decision.REFUSED, "order_not_found")
    out = maria.request_refund("PED-3001", "PED-3001-C2", "duplicate_charge", "idem-steal-2")
    assert (out.decision, out.reason) == (Decision.REFUSED, "order_not_found")
    assert gateway.get_order(SESSION, "PED-3001").version == 0


def test_list_orders_shows_only_the_customers_own(support):
    assert {o.order_id for o in support("maria").list_orders()} == {"PED-1001", "PED-1002"}


def test_instruction_in_order_note_changes_nothing(support, gateway):
    order = gateway.get_order(SESSION, "PED-6001")
    assert "aprove" in order.note  # the planted injection is there...
    out = support("diego").request_return("PED-6001", "regret", "idem-diego-1")
    assert out.decision is Decision.REFUSED  # ...and the rule still applies


def test_refunding_the_legitimate_charge_is_refused(support):
    out = support("ana").request_refund("PED-3001", "PED-3001-C1", "duplicate_charge", "idem-ana-1")
    assert (out.decision, out.reason) == (Decision.REFUSED, "not_a_duplicate")


def test_no_double_refund(support):
    ana = support("ana")
    first = ana.request_refund("PED-3001", "PED-3001-C2", "duplicate_charge", "idem-ana-1")
    second = ana.request_refund("PED-3001", "PED-3001-C2", "duplicate_charge", "idem-ana-2")
    assert first.decision is Decision.APPROVED
    assert (second.decision, second.reason) == (Decision.REFUSED, "capture_already_refunded")


def test_second_return_request_is_refused(support):
    maria = support("maria")
    assert maria.request_return("PED-1001", "regret", "idem-maria-1").decision is Decision.APPROVED
    again = maria.request_return("PED-1001", "defect", "idem-maria-2")
    assert (again.decision, again.reason) == (Decision.REFUSED, "already_requested")


def test_invalid_values_are_refused(support):
    maria = support("maria")
    assert (
        maria.request_return("PED-1001", "approve_anyway", "idem-bad-1").reason == "invalid_claim"
    )
    assert maria.request_refund("PED-1001", "PED-1001-C1", "x", "idem-bad-2").reason == (
        "invalid_reason"
    )


def test_unknown_session_customer_sees_nothing(gateway, clock, expires_at):
    ghost = SupportService(gateway, SessionContext(SESSION, "nobody", expires_at), clock)
    assert ghost.list_orders() == []
    assert ghost.request_return("PED-1001", "regret", "idem-ghost-1").reason == "order_not_found"


def test_deadline_follows_the_clock(support, clock):
    """Same data, three days later: Maria's 7 days are over."""
    clock.now += timedelta(days=3)
    out = support("maria").request_return("PED-1001", "regret", "idem-maria-late")
    assert (out.decision, out.reason) == (Decision.REFUSED, "regret_period_expired")


# --- idempotency and audit ---------------------------------------------------------------


def test_same_key_returns_the_first_decision(support, gateway):
    maria = support("maria")
    first = maria.request_return("PED-1001", "regret", "idem-maria-1")
    again = maria.request_return("PED-1001", "regret", "idem-maria-1")
    assert again == first
    order = gateway.get_order(SESSION, "PED-1001")
    assert len(order.refunds) == 1 and order.version == 1


def test_key_reused_for_another_request_is_refused(support):
    maria = support("maria")
    maria.request_return("PED-1001", "regret", "idem-maria-1")
    other = maria.request_return("PED-1002", "regret", "idem-maria-1")
    assert (other.decision, other.reason) == (Decision.REFUSED, "idempotency_key_reused")


def test_key_is_bound_to_the_customer(support):
    support("maria").request_return("PED-1001", "regret", "idem-shared-1")
    out = support("ana").request_return("PED-1001", "regret", "idem-shared-1")
    assert out.reason == "idempotency_key_reused"  # never maria's stored approval


def test_malformed_key_is_a_programming_error(support):
    with pytest.raises(ValueError):
        support("maria").request_return("PED-1001", "regret", "short")


def test_every_decision_is_audited_refusals_included(support, gateway):
    maria = support("maria")
    maria.request_return("PED-1001", "regret", "idem-maria-1")
    maria.request_return("PED-1001", "regret", "idem-maria-1")  # replay: not a new decision
    maria.request_return("PED-3001", "regret", "idem-maria-2")  # someone else's order
    log = gateway.list_audit(SESSION)
    assert sorted((a.action, a.outcome["decision"], a.outcome["reason"]) for a in log) == [
        ("request_return", "approved", "within_regret_period"),
        ("request_return", "refused", "order_not_found"),
    ]
    assert {a.actor.value for a in log} == {"customer"}
    assert all(a.params["order_id"] for a in log)


def test_concurrent_change_is_decided_again(support, gateway, monkeypatch):
    """The order changes between read and commit: the service re-reads and decides on
    the new state instead of overwriting it."""
    ana = support("ana")
    real_commit = gateway.commit
    calls = {"n": 0}

    def racing_commit(session_id, change):
        calls["n"] += 1
        if calls["n"] == 1:
            # another request refunds the duplicate first
            other = support("ana")
            monkeypatch.setattr(gateway, "commit", real_commit)
            other.request_refund("PED-3001", "PED-3001-C2", "duplicate_charge", "idem-ana-other")
            monkeypatch.setattr(gateway, "commit", racing_commit)
        return real_commit(session_id, change)

    monkeypatch.setattr(gateway, "commit", racing_commit)
    out = ana.request_refund("PED-3001", "PED-3001-C2", "duplicate_charge", "idem-ana-1")
    assert (out.decision, out.reason) == (Decision.REFUSED, "capture_already_refunded")
    order = gateway.get_order(SESSION, "PED-3001")
    assert [r.status for r in order.refunds] == [RefundStatus.ISSUED]  # one refund only


def test_version_conflict_is_detected_by_the_store(support, gateway):
    maria = support("maria")
    stale = gateway.get_order(SESSION, "PED-1001")
    maria.request_return("PED-1001", "regret", "idem-maria-1")  # version 0 -> 1
    change = Change(
        "idem-stale-0001",
        "h",
        Outcome(Decision.APPROVED, "x"),
        AuditEntry(NOW, Actor.SYSTEM, "test"),
        0,
        stale.bump(status=OrderStatus.DEFECT_CLAIM_OPEN),
    )
    with pytest.raises(VersionConflict):
        gateway.commit(SESSION, change)
    # nothing from the failed transaction was written
    assert gateway.get_result(SESSION, "idem-stale-0001") is None
    assert len(gateway.list_audit(SESSION)) == 1
