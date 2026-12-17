"""Table tests of the CDC deadline calculator.

`for_lawyer` marks the rows that rest on a reading of the law (day counting, weekends,
hidden defects, a complaint that stops the period). They were written by the author,
who has no legal background, and wait for review by a lawyer.
"""

from datetime import date, timedelta

import pytest

from ops_agent.domain import Channel
from ops_agent.rules.deadlines import Claim, DeadlineCase, Verdict, check_deadline

TODAY = date(2026, 12, 8)  # a Tuesday


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


R, D = Claim.REGRET, Claim.DEFECT
ON, IN = Channel.ONLINE, Channel.IN_STORE

# id, claim, channel, durable, delivered_on, today, prior_complaint, verdict, reason, for_lawyer
CASES = [
    # --- art. 49: regret, 7 days, outside the store ---
    ("regret-day-0", R, ON, True, TODAY, TODAY, False, Verdict.IN_TIME, "within_regret_period", False),
    ("regret-day-5", R, ON, True, ago(5), TODAY, False, Verdict.IN_TIME, "within_regret_period", False),
    ("regret-day-7-last", R, ON, True, ago(7), TODAY, False, Verdict.IN_TIME, "within_regret_period", True),
    ("regret-day-8", R, ON, True, ago(8), TODAY, False, Verdict.EXPIRED, "regret_period_expired", True),
    ("regret-day-12", R, ON, True, ago(12), TODAY, False, Verdict.EXPIRED, "regret_period_expired", False),
    ("regret-phone", R, Channel.PHONE, False, ago(3), TODAY, False, Verdict.IN_TIME, "within_regret_period", False),
    ("regret-in-store", R, IN, True, ago(1), TODAY, False, Verdict.NOT_APPLICABLE, "in_store_purchase", False),
    # deadline 2026-12-05 is a Saturday: escalate until Monday, expired from Tuesday
    ("regret-ends-saturday-sunday", R, ON, True, date(2026, 11, 28), date(2026, 12, 6), False, Verdict.ESCALATE, "period_ended_on_weekend", True),
    ("regret-ends-saturday-monday", R, ON, True, date(2026, 11, 28), date(2026, 12, 7), False, Verdict.ESCALATE, "period_ended_on_weekend", True),
    ("regret-ends-saturday-tuesday", R, ON, True, date(2026, 11, 28), date(2026, 12, 8), False, Verdict.EXPIRED, "regret_period_expired", True),
    ("regret-not-delivered", R, ON, True, None, TODAY, False, Verdict.ESCALATE, "not_delivered", False),
    ("regret-delivery-in-future", R, ON, True, TODAY + timedelta(days=1), TODAY, False, Verdict.ESCALATE, "delivery_date_in_future", False),
    # --- art. 26: defects, 30 days non-durable, 90 days durable ---
    ("defect-durable-40", D, ON, True, ago(40), TODAY, False, Verdict.IN_TIME, "within_defect_period", False),
    ("defect-durable-90-last", D, ON, True, ago(90), TODAY, False, Verdict.IN_TIME, "within_defect_period", True),
    ("defect-durable-91", D, ON, True, ago(91), TODAY, False, Verdict.ESCALATE, "possible_hidden_defect", True),
    ("defect-durable-120", D, ON, True, ago(120), TODAY, False, Verdict.ESCALATE, "possible_hidden_defect", True),
    ("defect-non-durable-30-last", D, ON, False, ago(30), TODAY, False, Verdict.IN_TIME, "within_defect_period", True),
    ("defect-non-durable-31", D, ON, False, ago(31), TODAY, False, Verdict.ESCALATE, "possible_hidden_defect", True),
    ("defect-in-store", D, IN, False, ago(10), TODAY, False, Verdict.IN_TIME, "within_defect_period", False),
    ("defect-prior-complaint", D, ON, True, ago(100), TODAY, True, Verdict.ESCALATE, "prior_complaint_stops_period", True),
    ("defect-prior-complaint-in-time", D, ON, True, ago(10), TODAY, True, Verdict.IN_TIME, "within_defect_period", False),
    ("defect-not-delivered", D, ON, True, None, TODAY, False, Verdict.ESCALATE, "not_delivered", False),
]  # fmt: skip


@pytest.mark.parametrize(
    "claim,channel,durable,delivered,today,prior,verdict,reason,for_lawyer",
    [c[1:] for c in CASES],
    ids=[c[0] for c in CASES],
)
def test_deadline_table(
    claim, channel, durable, delivered, today, prior, verdict, reason, for_lawyer
):
    result = check_deadline(DeadlineCase(claim, channel, durable, delivered, today, prior))
    assert (result.verdict, result.reason) == (verdict, reason)


def test_deadline_and_days_left():
    r = check_deadline(DeadlineCase(R, ON, True, ago(5), TODAY))
    assert (r.deadline, r.days_left, r.rule) == (ago(5) + timedelta(days=7), 2, "CDC art. 49")
    r = check_deadline(DeadlineCase(D, ON, False, ago(10), TODAY))
    assert (r.deadline, r.days_left, r.rule) == (ago(10) + timedelta(days=30), 20, "CDC art. 26, I")
    r = check_deadline(DeadlineCase(D, ON, True, ago(10), TODAY))
    assert (r.days_left, r.rule) == (80, "CDC art. 26, II")


def test_never_refuses_a_defect_claim_on_its_own():
    """Over a year of delivery dates and both product kinds: in time or escalated."""
    for days in range(0, 400):
        for durable in (True, False):
            for prior in (True, False):
                r = check_deadline(DeadlineCase(D, ON, durable, ago(days), TODAY, prior))
                assert r.verdict in (Verdict.IN_TIME, Verdict.ESCALATE), (days, durable, prior)


def test_regret_never_in_time_after_day_7():
    for days in range(8, 60):
        r = check_deadline(DeadlineCase(R, ON, True, ago(days), TODAY))
        assert r.verdict is not Verdict.IN_TIME, days


def test_cases_marked_for_lawyer_are_listed():
    """Keeps the review list visible: the count changes only on purpose."""
    assert sum(1 for c in CASES if c[-1]) == 11
