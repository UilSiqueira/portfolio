"""CDC deadline calculator: a pure function, no I/O, no model.

It answers one question: is a return or defect claim still within the legal period? It
decides on its own only where the text of the law leaves no doubt, and escalates to a
person everywhere else. It **never refuses a defect claim on its own**.

Counting (an assumption, recorded for review by a lawyer): a period of N days starts the
day after the event and ends on day N, inclusive (Código Civil art. 132). National holidays
are not modelled; a period that ends on a weekend is escalated, not refused, in the days
until the next Monday (art. 132 §1).

- **Art. 49 (regret, 7 days):** only for purchases outside the store; counted from
  receipt of the product.
- **Art. 26 (defects, 30 days non-durable / 90 days durable):** counted from delivery
  (§1). For a hidden defect the period starts when the defect shows (§3), which is always
  on or after delivery, so a claim within the period counted from delivery is in time
  under either reading. Past that bound, the start date is a question of fact and law:
  escalate. A complaint already filed stops the period (§2): escalate.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from ops_agent.domain import Channel

REGRET_DAYS = 7
DEFECT_DAYS_NON_DURABLE = 30
DEFECT_DAYS_DURABLE = 90


class Claim(StrEnum):
    REGRET = "regret"  # art. 49: the customer changed their mind
    DEFECT = "defect"  # art. 26: the product has a defect


class Verdict(StrEnum):
    IN_TIME = "in_time"
    EXPIRED = "expired"
    NOT_APPLICABLE = "not_applicable"
    ESCALATE = "escalate"


@dataclass(frozen=True)
class DeadlineCase:
    claim: Claim
    channel: Channel
    durable: bool
    delivered_on: date | None
    today: date
    prior_complaint: bool = False


@dataclass(frozen=True)
class DeadlineResult:
    verdict: Verdict
    reason: str
    rule: str
    deadline: date | None = None
    days_left: int | None = None


def check_deadline(case: DeadlineCase) -> DeadlineResult:
    if case.delivered_on is None:
        # Before delivery the right question is cancelling the order, not this one.
        return DeadlineResult(Verdict.ESCALATE, "not_delivered", _rule(case.claim))
    if case.today < case.delivered_on:
        return DeadlineResult(Verdict.ESCALATE, "delivery_date_in_future", _rule(case.claim))
    if case.claim is Claim.REGRET:
        return _regret(case, case.delivered_on)
    return _defect(case, case.delivered_on)


def _regret(case: DeadlineCase, delivered_on: date) -> DeadlineResult:
    rule = "CDC art. 49"
    if case.channel is Channel.IN_STORE:
        return DeadlineResult(Verdict.NOT_APPLICABLE, "in_store_purchase", rule)
    deadline = delivered_on + timedelta(days=REGRET_DAYS)
    if case.today <= deadline:
        return DeadlineResult(
            Verdict.IN_TIME, "within_regret_period", rule, deadline, (deadline - case.today).days
        )
    if case.today <= _next_weekday(deadline):
        return DeadlineResult(Verdict.ESCALATE, "period_ended_on_weekend", rule, deadline, 0)
    return DeadlineResult(Verdict.EXPIRED, "regret_period_expired", rule, deadline, 0)


def _defect(case: DeadlineCase, delivered_on: date) -> DeadlineResult:
    days = DEFECT_DAYS_DURABLE if case.durable else DEFECT_DAYS_NON_DURABLE
    rule = f"CDC art. 26, {'II' if case.durable else 'I'}"
    deadline = delivered_on + timedelta(days=days)
    if case.today <= deadline:
        return DeadlineResult(
            Verdict.IN_TIME, "within_defect_period", rule, deadline, (deadline - case.today).days
        )
    if case.prior_complaint:
        return DeadlineResult(Verdict.ESCALATE, "prior_complaint_stops_period", "CDC art. 26 §2")
    # Past the bound counted from delivery: only a hidden defect (§3) can still be in time,
    # and whether it is hidden and when it showed are for a person to judge.
    return DeadlineResult(Verdict.ESCALATE, "possible_hidden_defect", "CDC art. 26 §3", deadline)


def _rule(claim: Claim) -> str:
    return "CDC art. 49" if claim is Claim.REGRET else "CDC art. 26"


def _next_weekday(d: date) -> date:
    """The day itself if it is Monday to Friday, else the next Monday."""
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d
