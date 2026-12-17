from datetime import UTC, date, datetime, timedelta

from ops_agent.domain import (
    Capture,
    CaptureStatus,
    Channel,
    Item,
    Order,
    OrderStatus,
    Refund,
    RefundStatus,
)
from ops_agent.rules.refunds import (
    AUTO_REFUND_LIMIT_CENTS,
    DisputeReason,
    DisputeVerdict,
    check_dispute,
)

T0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
DUP = DisputeReason.DUPLICATE_CHARGE


def order(price: int, *captures: Capture, status=OrderStatus.DELIVERED, refunds=()) -> Order:
    return Order(
        order_id="O-1",
        customer_id="c",
        channel=Channel.ONLINE,
        status=status,
        placed_on=date(2026, 12, 1),
        delivered_on=date(2026, 12, 3),
        items=(Item("SKU", "Produto", "Product", True, price),),
        captures=captures,
        refunds=refunds,
    )


def cap(cid: str, amount: int, minutes: int = 0, status=CaptureStatus.CAPTURED) -> Capture:
    return Capture(cid, amount, T0 + timedelta(minutes=minutes), status)


def test_second_identical_capture_is_refunded():
    r = check_dispute(order(10_000, cap("C1", 10_000), cap("C2", 10_000, 2)), "C2", DUP)
    assert (r.verdict, r.amount_cents) == (DisputeVerdict.REFUND, 10_000)


def test_first_capture_is_not_the_duplicate():
    r = check_dispute(order(10_000, cap("C1", 10_000), cap("C2", 10_000, 2)), "C1", DUP)
    assert (r.verdict, r.reason) == (DisputeVerdict.REFUSE, "not_a_duplicate")


def test_single_capture_is_not_a_duplicate():
    r = check_dispute(order(10_000, cap("C1", 10_000)), "C1", DUP)
    assert r.verdict is DisputeVerdict.REFUSE


def test_split_payment_is_not_a_duplicate():
    """Two captures of half the total: same amount, but nothing charged in excess."""
    r = check_dispute(order(10_000, cap("C1", 5_000), cap("C2", 5_000, 2)), "C2", DUP)
    assert (r.verdict, r.reason) == (DisputeVerdict.REFUSE, "not_a_duplicate")


def test_above_limit_needs_a_person():
    big = AUTO_REFUND_LIMIT_CENTS + 1
    r = check_dispute(order(big, cap("C1", big), cap("C2", big, 2)), "C2", DUP)
    assert (r.verdict, r.amount_cents) == (DisputeVerdict.NEEDS_APPROVAL, big)


def test_exactly_at_limit_is_refunded():
    lim = AUTO_REFUND_LIMIT_CENTS
    r = check_dispute(order(lim, cap("C1", lim), cap("C2", lim, 2)), "C2", DUP)
    assert r.verdict is DisputeVerdict.REFUND


def test_capture_already_refunded_or_pending():
    for status in (CaptureStatus.REFUNDED, CaptureStatus.REFUND_PENDING):
        o = order(10_000, cap("C1", 10_000), cap("C2", 10_000, 2, status))
        r = check_dispute(o, "C2", DUP)
        assert (r.verdict, r.reason) == (DisputeVerdict.REFUSE, f"capture_already_{status}")


def test_unknown_capture():
    r = check_dispute(order(10_000, cap("C1", 10_000)), "C9", DUP)
    assert (r.verdict, r.reason) == (DisputeVerdict.REFUSE, "capture_not_found")


def test_other_reasons_go_to_a_person():
    o = order(10_000, cap("C1", 10_000))
    for reason in (DisputeReason.NOT_RECOGNIZED, DisputeReason.WRONG_AMOUNT):
        assert check_dispute(o, "C1", reason).verdict is DisputeVerdict.ESCALATE


def test_after_a_return_the_duplicate_is_still_refundable():
    returned = Refund("R-1", 10_000, "regret_return", RefundStatus.ISSUED, T0)
    o = order(
        10_000,
        cap("C1", 10_000),
        cap("C2", 10_000, 2),
        status=OrderStatus.RETURN_APPROVED,
        refunds=(returned,),
    )
    assert check_dispute(o, "C2", DUP).verdict is DisputeVerdict.REFUND
    # ...but not the original charge, already covered by the return
    assert check_dispute(o, "C1", DUP).verdict is DisputeVerdict.REFUSE


def test_after_a_return_without_duplicate_nothing_is_refundable():
    returned = Refund("R-1", 10_000, "regret_return", RefundStatus.ISSUED, T0)
    o = order(10_000, cap("C1", 10_000), status=OrderStatus.RETURN_APPROVED, refunds=(returned,))
    assert check_dispute(o, "C1", DUP).verdict is DisputeVerdict.REFUSE
