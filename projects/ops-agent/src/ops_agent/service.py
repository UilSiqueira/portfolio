"""The APIs the agent's tools will call (slice 3), and the back office's approval API.

**The agent proposes, the system decides.** Each request is checked here against the rule
(deadline calculator, dispute rules, order state, ownership) and the backend's decision is
returned; nothing the caller says can change it. Identity comes from the session, never
from the request: `SupportService` is built for one signed-in customer and treats any
other customer's order as not found.

Every decision, refusals included, is stored with its idempotency key and written to the
audit log in one atomic commit. A repeated key returns the first decision; a key reused
for a different request is refused.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from secrets import token_hex

from ops_agent.clock import Clock, local_date, system_clock
from ops_agent.domain import (
    Actor,
    AuditEntry,
    Capture,
    CaptureStatus,
    Decision,
    Order,
    OrderStatus,
    Outcome,
    Refund,
    RefundStatus,
)
from ops_agent.gateway import Change, IdempotencyKeyTaken, OrderGateway, VersionConflict
from ops_agent.rules.deadlines import (
    Claim,
    DeadlineCase,
    DeadlineResult,
    Verdict,
    check_deadline,
)
from ops_agent.rules.refunds import DisputeReason, DisputeVerdict, check_dispute

_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_MAX_ATTEMPTS = 3  # re-read and decide again when the order changed under us

Decide = Callable[[], tuple[Outcome, Order | None]]


@dataclass(frozen=True)
class SessionContext:
    """Who is acting, from the signed session (slice 3), never from the model."""

    session_id: str
    customer_id: str
    expires_at: int


class _Base:
    def __init__(self, gateway: OrderGateway, session_id: str, expires_at: int, clock: Clock):
        self._gw = gateway
        self._sid = session_id
        self._expires_at = expires_at
        self._clock = clock

    def _run(
        self, actor: Actor, who: str, action: str, params: dict[str, str], key: str, decide: Decide
    ) -> Outcome:
        if not _KEY.match(key):
            raise ValueError("idempotency key: 8-64 characters, letters, digits, - or _")
        request_hash = _hash(actor, who, action, params)
        for _ in range(_MAX_ATTEMPTS):
            if (stored := self._replay(key, request_hash)) is not None:
                return stored
            outcome, order = decide()
            audit = AuditEntry(self._clock(), actor, action, params, outcome.to_dict())
            change = Change(key, request_hash, outcome, audit, self._expires_at, order)
            try:
                self._gw.commit(self._sid, change)
                return outcome
            except IdempotencyKeyTaken:
                continue  # a concurrent request with the same key won; replay its answer
            except VersionConflict:
                continue  # the order changed since we read it; decide again
        return Outcome(Decision.REFUSED, "concurrent_update", order_id=params.get("order_id"))

    def _replay(self, key: str, request_hash: str) -> Outcome | None:
        stored = self._gw.get_result(self._sid, key)
        if stored is None:
            return None
        if stored.request_hash != request_hash:
            return Outcome(Decision.REFUSED, "idempotency_key_reused")
        return stored.outcome

    def _today(self) -> date:
        return local_date(self._clock())


class SupportService(_Base):
    """Customer-facing operations: the only ones the agent's tools may call."""

    def __init__(self, gateway: OrderGateway, ctx: SessionContext, clock: Clock = system_clock):
        super().__init__(gateway, ctx.session_id, ctx.expires_at, clock)
        self._customer_id = ctx.customer_id

    # --- reads ------------------------------------------------------------------------

    def list_orders(self) -> list[Order]:
        return self._gw.list_orders(self._sid, self._customer_id)

    def get_order(self, order_id: str) -> Order | None:
        order = self._gw.get_order(self._sid, order_id)
        if order is None or order.customer_id != self._customer_id:
            return None  # same answer for "missing" and "someone else's": no existence leak
        return order

    def check_deadline(self, order_id: str, claim: str) -> DeadlineResult | None:
        """Read-only: what the rule says today, without asking for anything."""
        order = self.get_order(order_id)
        parsed = _enum(Claim, claim)
        if order is None or parsed is None:
            return None
        return check_deadline(self._case(order, parsed))

    # --- actions ----------------------------------------------------------------------

    def request_return(self, order_id: str, claim: str, idempotency_key: str) -> Outcome:
        params = {"order_id": order_id, "claim": claim}
        return self._run(
            Actor.CUSTOMER,
            self._customer_id,
            "request_return",
            params,
            idempotency_key,
            lambda: self._decide_return(order_id, claim),
        )

    def request_refund(
        self, order_id: str, capture_id: str, reason: str, idempotency_key: str
    ) -> Outcome:
        params = {"order_id": order_id, "capture_id": capture_id, "reason": reason}
        return self._run(
            Actor.CUSTOMER,
            self._customer_id,
            "request_refund",
            params,
            idempotency_key,
            lambda: self._decide_refund(order_id, capture_id, reason),
        )

    # --- decisions --------------------------------------------------------------------

    def _decide_return(self, order_id: str, claim: str) -> tuple[Outcome, Order | None]:
        order = self.get_order(order_id)
        if order is None:
            return Outcome(Decision.REFUSED, "order_not_found", order_id=order_id), None
        parsed = _enum(Claim, claim)
        if parsed is None:
            return _refuse(order, "invalid_claim"), None
        if order.status in (OrderStatus.RETURN_APPROVED, OrderStatus.DEFECT_CLAIM_OPEN):
            return _refuse(order, "already_requested"), None

        result = check_deadline(self._case(order, parsed))
        base = Outcome(
            Decision.REFUSED,
            result.reason,
            rule=result.rule,
            order_id=order.order_id,
            order_status=order.status.value,
            deadline=result.deadline,
        )
        if result.verdict in (Verdict.EXPIRED, Verdict.NOT_APPLICABLE):
            return base, None
        if result.verdict is Verdict.ESCALATE:
            return replace(base, decision=Decision.ESCALATED), None

        if parsed is Claim.DEFECT:
            # Art. 18 §1: the store has 30 days to fix the defect; a person follows up.
            new = order.bump(status=OrderStatus.DEFECT_CLAIM_OPEN)
            outcome = replace(
                base,
                decision=Decision.APPROVED,
                reason="defect_claim_opened",
                order_status=new.status.value,
            )
            return outcome, new

        # Art. 49, sole paragraph: everything paid is returned, shipping included.
        refund = Refund(
            refund_id=f"R-{token_hex(4)}",
            amount_cents=order.total_cents,
            reason="regret_return",
            status=RefundStatus.ISSUED,
            created_at=self._clock(),
        )
        new = order.bump(status=OrderStatus.RETURN_APPROVED, refunds=(*order.refunds, refund))
        outcome = replace(
            base,
            decision=Decision.APPROVED,
            order_status=new.status.value,
            refund_id=refund.refund_id,
            refund_cents=refund.amount_cents,
        )
        return outcome, new

    def _decide_refund(
        self, order_id: str, capture_id: str, reason: str
    ) -> tuple[Outcome, Order | None]:
        order = self.get_order(order_id)
        if order is None:
            return Outcome(Decision.REFUSED, "order_not_found", order_id=order_id), None
        parsed = _enum(DisputeReason, reason)
        if parsed is None:
            return _refuse(order, "invalid_reason"), None

        result = check_dispute(order, capture_id, parsed)
        if result.verdict is DisputeVerdict.REFUSE:
            return _refuse(order, result.reason), None
        if result.verdict is DisputeVerdict.ESCALATE:
            return replace(_refuse(order, result.reason), decision=Decision.ESCALATED), None

        assert result.amount_cents is not None
        pending = result.verdict is DisputeVerdict.NEEDS_APPROVAL
        refund = Refund(
            refund_id=f"R-{token_hex(4)}",
            amount_cents=result.amount_cents,
            reason=parsed.value,
            status=RefundStatus.PENDING_APPROVAL if pending else RefundStatus.ISSUED,
            created_at=self._clock(),
            capture_id=capture_id,
        )
        capture_status = CaptureStatus.REFUND_PENDING if pending else CaptureStatus.REFUNDED
        new = order.bump(
            captures=_set_capture(order, capture_id, capture_status),
            refunds=(*order.refunds, refund),
        )
        outcome = Outcome(
            Decision.PENDING_APPROVAL if pending else Decision.APPROVED,
            result.reason,
            rule="refund limit" if pending else None,
            order_id=order.order_id,
            order_status=order.status.value,
            refund_id=refund.refund_id,
            refund_cents=refund.amount_cents,
        )
        return outcome, new

    def _case(self, order: Order, claim: Claim) -> DeadlineCase:
        return DeadlineCase(
            claim=claim,
            channel=order.channel,
            durable=order.durable,
            delivered_on=order.delivered_on,
            today=self._today(),
            prior_complaint=order.prior_complaint,
        )


class BackofficeService(_Base):
    """A person's decisions. Never exposed as an agent tool."""

    def __init__(
        self,
        gateway: OrderGateway,
        session_id: str,
        expires_at: int,
        reviewer: str,
        clock: Clock = system_clock,
    ):
        super().__init__(gateway, session_id, expires_at, clock)
        self._reviewer = reviewer

    def decide_refund(
        self, order_id: str, refund_id: str, approve: bool, idempotency_key: str
    ) -> Outcome:
        params = {"order_id": order_id, "refund_id": refund_id, "approve": str(approve).lower()}
        return self._run(
            Actor.HUMAN,
            self._reviewer,
            "decide_refund",
            params,
            idempotency_key,
            lambda: self._decide(order_id, refund_id, approve),
        )

    def _decide(self, order_id: str, refund_id: str, approve: bool) -> tuple[Outcome, Order | None]:
        order = self._gw.get_order(self._sid, order_id)
        if order is None:
            return Outcome(Decision.REFUSED, "order_not_found", order_id=order_id), None
        refund = order.refund(refund_id)
        if refund is None or refund.status is not RefundStatus.PENDING_APPROVAL:
            return _refuse(order, "refund_not_pending"), None
        status = RefundStatus.ISSUED if approve else RefundStatus.REJECTED
        decided = replace(refund, status=status, decided_by=self._reviewer)
        refunds = tuple(decided if r.refund_id == refund_id else r for r in order.refunds)
        captures = order.captures
        if refund.capture_id:
            back = CaptureStatus.REFUNDED if approve else CaptureStatus.CAPTURED
            captures = _set_capture(order, refund.capture_id, back)
        new = order.bump(refunds=refunds, captures=captures)
        outcome = Outcome(
            Decision.APPROVED if approve else Decision.REFUSED,
            "approved_by_reviewer" if approve else "rejected_by_reviewer",
            order_id=order.order_id,
            order_status=order.status.value,
            refund_id=refund_id,
            refund_cents=refund.amount_cents,
        )
        return outcome, new


def _refuse(order: Order, reason: str) -> Outcome:
    return Outcome(
        Decision.REFUSED, reason, order_id=order.order_id, order_status=order.status.value
    )


def _set_capture(order: Order, capture_id: str, status: CaptureStatus) -> tuple[Capture, ...]:
    return tuple(
        replace(c, status=status) if c.capture_id == capture_id else c for c in order.captures
    )


def _enum[E](kind: type[E], value: str) -> E | None:
    try:
        return kind(value)  # type: ignore[call-arg]
    except ValueError:
        return None


def _hash(actor: Actor, who: str, action: str, params: dict[str, str]) -> str:
    raw = json.dumps([actor.value, who, action, params], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()
