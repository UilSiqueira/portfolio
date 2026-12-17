"""The store behind the agent's tools (ADR-0005): a DynamoDB adapter now, the phase 2 saga's
order API later. Rules live in the services; the gateway only stores, and makes every
change atomic: the idempotency record, the audit entry and the new order version are
written together or not at all."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ops_agent.domain import AuditEntry, Customer, Order, Outcome


@dataclass(frozen=True)
class StoredResult:
    """What an idempotency key already produced, and a hash of the request it came with."""

    request_hash: str
    outcome: Outcome


@dataclass(frozen=True)
class Change:
    idempotency_key: str
    request_hash: str
    outcome: Outcome
    audit: AuditEntry
    expires_at: int  # epoch seconds: the session's TTL, copied to every item written
    order: Order | None = None  # new version; the store checks that order.version - 1 is live


class IdempotencyKeyTaken(Exception):
    """Another request committed with the same key first."""


class VersionConflict(Exception):
    """The order changed since it was read."""


class OrderGateway(Protocol):
    def seed(
        self, session_id: str, customers: list[Customer], orders: list[Order], expires_at: int
    ) -> None: ...

    def get_customer(self, session_id: str, customer_id: str) -> Customer | None: ...

    def get_order(self, session_id: str, order_id: str) -> Order | None: ...

    def list_orders(self, session_id: str, customer_id: str) -> list[Order]: ...

    def get_result(self, session_id: str, idempotency_key: str) -> StoredResult | None: ...

    def commit(self, session_id: str, change: Change) -> None:
        """Raises IdempotencyKeyTaken or VersionConflict; on either, nothing was written."""
        ...

    def list_audit(self, session_id: str) -> list[AuditEntry]: ...
