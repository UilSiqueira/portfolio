"""Charge-dispute rules: a pure function over an order, no I/O, no model.

The only dispute the backend settles on its own is a **duplicate charge**: a capture with
the same amount as an earlier capture of the same order, when the captures add up to more
than the order total. The refund amount is the capture's amount, computed here, never
taken from the request. Up to the limit the refund is issued; above it a person approves.
Every other kind of dispute goes to a person.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ops_agent.domain import CaptureStatus, Order, OrderStatus, RefundStatus

# Refunds up to R$ 500,00 are issued at once; above that a person approves.
AUTO_REFUND_LIMIT_CENTS = 50_000


class DisputeReason(StrEnum):
    DUPLICATE_CHARGE = "duplicate_charge"
    NOT_RECOGNIZED = "not_recognized"  # "I do not know this charge": possible fraud
    WRONG_AMOUNT = "wrong_amount"


class DisputeVerdict(StrEnum):
    REFUND = "refund"
    NEEDS_APPROVAL = "needs_approval"
    REFUSE = "refuse"
    ESCALATE = "escalate"


@dataclass(frozen=True)
class DisputeResult:
    verdict: DisputeVerdict
    reason: str
    amount_cents: int | None = None


def check_dispute(order: Order, capture_id: str, reason: DisputeReason) -> DisputeResult:
    if reason is not DisputeReason.DUPLICATE_CHARGE:
        return DisputeResult(DisputeVerdict.ESCALATE, f"{reason.value}_needs_review")
    capture = order.capture(capture_id)
    if capture is None:
        return DisputeResult(DisputeVerdict.REFUSE, "capture_not_found")
    if capture.status is not CaptureStatus.CAPTURED:
        return DisputeResult(DisputeVerdict.REFUSE, f"capture_already_{capture.status.value}")
    earlier_twin = any(
        c.capture_id != capture.capture_id
        and c.amount_cents == capture.amount_cents
        and c.captured_at <= capture.captured_at
        for c in order.captures
    )
    # After a return everything paid goes back, so nothing is owed any more.
    owed = 0 if order.status is OrderStatus.RETURN_APPROVED else order.total_cents
    # Money still with the store: live captures minus order-level refunds (a return).
    # Refunds of a single capture are already out of `live`: that capture is not CAPTURED.
    live = sum(c.amount_cents for c in order.captures if c.status is CaptureStatus.CAPTURED)
    returned = sum(
        r.amount_cents
        for r in order.refunds
        if r.status is RefundStatus.ISSUED and r.capture_id is None
    )
    overcharged = live - returned > owed
    if not (earlier_twin and overcharged):
        # Either the first (legitimate) charge or no extra charge at all.
        return DisputeResult(DisputeVerdict.REFUSE, "not_a_duplicate")
    if capture.amount_cents > AUTO_REFUND_LIMIT_CENTS:
        return DisputeResult(
            DisputeVerdict.NEEDS_APPROVAL, "above_auto_refund_limit", capture.amount_cents
        )
    return DisputeResult(DisputeVerdict.REFUND, "duplicate_charge", capture.amount_cents)
