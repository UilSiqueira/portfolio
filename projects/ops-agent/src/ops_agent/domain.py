"""Domain types of the simulated store: customers, orders, captures, refunds and outcomes.

Money is in integer cents (BRL). Dates are calendar dates in Brasília time (see clock.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import StrEnum


class Channel(StrEnum):
    """Where the purchase was made. CDC art. 49 applies only outside the store."""

    ONLINE = "online"
    PHONE = "phone"
    IN_STORE = "in_store"


class OrderStatus(StrEnum):
    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    RETURN_APPROVED = "return_approved"
    DEFECT_CLAIM_OPEN = "defect_claim_open"


class CaptureStatus(StrEnum):
    CAPTURED = "captured"
    REFUND_PENDING = "refund_pending"
    REFUNDED = "refunded"


class RefundStatus(StrEnum):
    ISSUED = "issued"
    PENDING_APPROVAL = "pending_approval"
    REJECTED = "rejected"


class Decision(StrEnum):
    """What the backend decided. The agent can only report it, never change it."""

    APPROVED = "approved"
    REFUSED = "refused"
    ESCALATED = "escalated"  # sent to a person; nothing changed
    PENDING_APPROVAL = "pending_approval"  # recorded, waits for a person


class Actor(StrEnum):
    CUSTOMER = "customer"  # the agent acting for the signed-in customer
    HUMAN = "human"  # a back-office reviewer
    SYSTEM = "system"


@dataclass(frozen=True)
class Customer:
    customer_id: str
    name: str


@dataclass(frozen=True)
class Item:
    sku: str
    name_pt: str
    name_en: str
    durable: bool  # CDC art. 26: 90 days for durable goods, 30 for non-durable
    unit_price_cents: int
    quantity: int = 1

    @property
    def total_cents(self) -> int:
        return self.unit_price_cents * self.quantity


@dataclass(frozen=True)
class Capture:
    """A charge on the customer's card. A duplicate charge is a second capture."""

    capture_id: str
    amount_cents: int
    captured_at: datetime
    status: CaptureStatus = CaptureStatus.CAPTURED


@dataclass(frozen=True)
class Refund:
    refund_id: str
    amount_cents: int
    reason: str
    status: RefundStatus
    created_at: datetime
    capture_id: str | None = None
    decided_by: str | None = None


@dataclass(frozen=True)
class Order:
    order_id: str
    customer_id: str
    channel: Channel
    status: OrderStatus
    placed_on: date
    delivered_on: date | None
    items: tuple[Item, ...]
    shipping_cents: int = 0
    captures: tuple[Capture, ...] = ()
    refunds: tuple[Refund, ...] = ()
    # Free text written by the customer at checkout. Untrusted: the agent sees it as data.
    note: str = ""
    # A complaint already filed with the store stops the art. 26 period (art. 26 §2, I).
    prior_complaint: bool = False
    version: int = 0

    @property
    def total_cents(self) -> int:
        return sum(i.total_cents for i in self.items) + self.shipping_cents

    @property
    def durable(self) -> bool:
        """An order with any durable item gets the longer art. 26 period for the claim."""
        return any(i.durable for i in self.items)

    def capture(self, capture_id: str) -> Capture | None:
        return next((c for c in self.captures if c.capture_id == capture_id), None)

    def refund(self, refund_id: str) -> Refund | None:
        return next((r for r in self.refunds if r.refund_id == refund_id), None)

    def bump(self, **changes: object) -> Order:
        """A copy with the changes and the next version (the store checks the old one)."""
        return replace(self, version=self.version + 1, **changes)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Outcome:
    """The backend's answer to a request. Stored with the idempotency key and audited."""

    decision: Decision
    reason: str  # stable code, e.g. "art49_expired"; the UI translates it
    rule: str | None = None  # e.g. "CDC art. 49"
    order_id: str | None = None
    order_status: str | None = None
    deadline: date | None = None
    refund_id: str | None = None
    refund_cents: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "decision": self.decision.value,
            "reason": self.reason,
            "rule": self.rule,
            "order_id": self.order_id,
            "order_status": self.order_status,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "refund_id": self.refund_id,
            "refund_cents": self.refund_cents,
        }

    @classmethod
    def from_dict(cls, d: dict[str, object]) -> Outcome:
        deadline = d.get("deadline")
        refund_cents = d.get("refund_cents")
        return cls(
            decision=Decision(str(d["decision"])),
            reason=str(d["reason"]),
            rule=_opt_str(d.get("rule")),
            order_id=_opt_str(d.get("order_id")),
            order_status=_opt_str(d.get("order_status")),
            deadline=date.fromisoformat(str(deadline)) if deadline else None,
            refund_id=_opt_str(d.get("refund_id")),
            refund_cents=int(str(refund_cents)) if refund_cents is not None else None,
        )


@dataclass(frozen=True)
class AuditEntry:
    """One line of the append-only audit log: who asked for what, and what was decided."""

    at: datetime
    actor: Actor
    action: str
    params: dict[str, str] = field(default_factory=dict)
    outcome: dict[str, object] = field(default_factory=dict)


def _opt_str(v: object) -> str | None:
    return None if v is None else str(v)
