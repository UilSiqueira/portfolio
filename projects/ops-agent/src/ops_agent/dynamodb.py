"""DynamoDB adapter of OrderGateway: one on-demand table, one partition per demo session.

Keys: PK = "S#<session>"; SK = "CUST#<id>", "ORDER#<id>", "IDEM#<key>" or
"AUDIT#<timestamp>#<random>". Every item carries `expires_at` (DynamoDB TTL), so a
session's copy of the store disappears on its own a few hours after it was seeded.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from secrets import token_hex
from typing import Any

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from ops_agent.domain import (
    Actor,
    AuditEntry,
    Capture,
    CaptureStatus,
    Channel,
    Customer,
    Item,
    Order,
    OrderStatus,
    Outcome,
    Refund,
    RefundStatus,
)
from ops_agent.gateway import Change, IdempotencyKeyTaken, StoredResult, VersionConflict

_ser = TypeSerializer()
_de = TypeDeserializer()


class DynamoDBGateway:
    def __init__(self, client: Any, table: str) -> None:
        self._db = client
        self._table = table

    # --- writes -----------------------------------------------------------------------

    def seed(
        self, session_id: str, customers: list[Customer], orders: list[Order], expires_at: int
    ) -> None:
        items = [_customer_item(session_id, c, expires_at) for c in customers]
        items += [_order_item(session_id, o, expires_at) for o in orders]
        for start in range(0, len(items), 25):  # BatchWriteItem takes at most 25
            pending = [{"PutRequest": {"Item": _dump(i)}} for i in items[start : start + 25]]
            for attempt in range(5):
                resp = self._db.batch_write_item(RequestItems={self._table: pending})
                pending = resp.get("UnprocessedItems", {}).get(self._table, [])
                if not pending:
                    break
                time.sleep(0.05 * 2**attempt)
            if pending:
                raise RuntimeError("seed: items left unprocessed after retries")

    def commit(self, session_id: str, change: Change) -> None:
        pk = _pk(session_id)
        idem = {
            "PK": pk,
            "SK": f"IDEM#{change.idempotency_key}",
            "request_hash": change.request_hash,
            "outcome": _clean(change.outcome.to_dict()),
            "expires_at": change.expires_at,
        }
        audit = _audit_item(session_id, change.audit, change.expires_at)
        ops: list[dict[str, Any]] = [
            {
                "Put": {
                    "TableName": self._table,
                    "Item": _dump(idem),
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            },
            {"Put": {"TableName": self._table, "Item": _dump(audit)}},
        ]
        if change.order is not None:
            ops.append(
                {
                    "Put": {
                        "TableName": self._table,
                        "Item": _dump(_order_item(session_id, change.order, change.expires_at)),
                        "ConditionExpression": "#v = :prev",
                        "ExpressionAttributeNames": {"#v": "version"},
                        "ExpressionAttributeValues": _dump({":prev": change.order.version - 1}),
                    }
                }
            )
        try:
            self._db.transact_write_items(TransactItems=ops)
        except ClientError as e:
            if e.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            codes = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
            if codes and codes[0] == "ConditionalCheckFailed":
                raise IdempotencyKeyTaken(change.idempotency_key) from e
            if len(codes) > 2 and codes[2] == "ConditionalCheckFailed":
                raise VersionConflict(change.order.order_id if change.order else "") from e
            raise

    # --- reads ------------------------------------------------------------------------

    def get_customer(self, session_id: str, customer_id: str) -> Customer | None:
        item = self._get(session_id, f"CUST#{customer_id}")
        return Customer(item["customer_id"], item["name"]) if item else None

    def get_order(self, session_id: str, order_id: str) -> Order | None:
        item = self._get(session_id, f"ORDER#{order_id}")
        return _order_from(item) if item else None

    def list_orders(self, session_id: str, customer_id: str) -> list[Order]:
        orders = [_order_from(i) for i in self._query(session_id, "ORDER#")]
        return [o for o in orders if o.customer_id == customer_id]

    def get_result(self, session_id: str, idempotency_key: str) -> StoredResult | None:
        item = self._get(session_id, f"IDEM#{idempotency_key}")
        if not item:
            return None
        return StoredResult(item["request_hash"], Outcome.from_dict(_unnum(item["outcome"])))

    def list_audit(self, session_id: str) -> list[AuditEntry]:
        return [
            AuditEntry(
                at=datetime.fromisoformat(i["at"]),
                actor=Actor(i["actor"]),
                action=i["action"],
                params=dict(i["params"]),
                outcome=_unnum(i["outcome"]),
            )
            for i in self._query(session_id, "AUDIT#")
        ]

    def _get(self, session_id: str, sk: str) -> dict[str, Any] | None:
        resp = self._db.get_item(
            TableName=self._table,
            Key=_dump({"PK": _pk(session_id), "SK": sk}),
            ConsistentRead=True,
        )
        return _load(resp["Item"]) if "Item" in resp else None

    def _query(self, session_id: str, prefix: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {
            "TableName": self._table,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :p)",
            "ExpressionAttributeValues": _dump({":pk": _pk(session_id), ":p": prefix}),
            "ConsistentRead": True,
        }
        while True:
            resp = self._db.query(**kwargs)
            out += [_load(i) for i in resp.get("Items", [])]
            if "LastEvaluatedKey" not in resp:
                return out
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


# --- encoding ---------------------------------------------------------------------------


def _pk(session_id: str) -> str:
    return f"S#{session_id}"


def _dump(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in item.items()}


def _load(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _de.deserialize(v) for k, v in item.items()}


def _clean(d: dict[str, object]) -> dict[str, object]:
    """DynamoDB maps cannot hold None in a useful way; drop the empty fields."""
    return {k: v for k, v in d.items() if v is not None}


def _unnum(v: Any) -> Any:
    """Numbers come back as Decimal; every number in this store is an integer."""
    if isinstance(v, dict):
        return {k: _unnum(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_unnum(x) for x in v]
    if hasattr(v, "as_integer_ratio") and not isinstance(v, bool | int):
        return int(v)
    return v


def _customer_item(session_id: str, c: Customer, expires_at: int) -> dict[str, Any]:
    return {
        "PK": _pk(session_id),
        "SK": f"CUST#{c.customer_id}",
        "customer_id": c.customer_id,
        "name": c.name,
        "expires_at": expires_at,
    }


def _audit_item(session_id: str, a: AuditEntry, expires_at: int) -> dict[str, Any]:
    return {
        "PK": _pk(session_id),
        "SK": f"AUDIT#{a.at.isoformat()}#{token_hex(4)}",
        "at": a.at.isoformat(),
        "actor": a.actor.value,
        "action": a.action,
        "params": a.params,
        "outcome": _clean(a.outcome),
        "expires_at": expires_at,
    }


def _order_item(session_id: str, o: Order, expires_at: int) -> dict[str, Any]:
    return {
        "PK": _pk(session_id),
        "SK": f"ORDER#{o.order_id}",
        "order_id": o.order_id,
        "customer_id": o.customer_id,
        "channel": o.channel.value,
        "status": o.status.value,
        "placed_on": o.placed_on.isoformat(),
        "delivered_on": o.delivered_on.isoformat() if o.delivered_on else None,
        "items": [
            {
                "sku": i.sku,
                "name_pt": i.name_pt,
                "name_en": i.name_en,
                "durable": i.durable,
                "unit_price_cents": i.unit_price_cents,
                "quantity": i.quantity,
            }
            for i in o.items
        ],
        "shipping_cents": o.shipping_cents,
        "captures": [
            {
                "capture_id": c.capture_id,
                "amount_cents": c.amount_cents,
                "captured_at": c.captured_at.isoformat(),
                "status": c.status.value,
            }
            for c in o.captures
        ],
        "refunds": [
            _clean(
                {
                    "refund_id": r.refund_id,
                    "amount_cents": r.amount_cents,
                    "reason": r.reason,
                    "status": r.status.value,
                    "created_at": r.created_at.isoformat(),
                    "capture_id": r.capture_id,
                    "decided_by": r.decided_by,
                }
            )
            for r in o.refunds
        ],
        "note": o.note,
        "prior_complaint": o.prior_complaint,
        "version": o.version,
        "expires_at": expires_at,
    }


def _order_from(raw: dict[str, Any]) -> Order:
    i = _unnum(raw)
    return Order(
        order_id=i["order_id"],
        customer_id=i["customer_id"],
        channel=Channel(i["channel"]),
        status=OrderStatus(i["status"]),
        placed_on=date.fromisoformat(i["placed_on"]),
        delivered_on=date.fromisoformat(i["delivered_on"]) if i.get("delivered_on") else None,
        items=tuple(
            Item(
                sku=x["sku"],
                name_pt=x["name_pt"],
                name_en=x["name_en"],
                durable=x["durable"],
                unit_price_cents=x["unit_price_cents"],
                quantity=x["quantity"],
            )
            for x in i["items"]
        ),
        shipping_cents=i["shipping_cents"],
        captures=tuple(
            Capture(
                capture_id=x["capture_id"],
                amount_cents=x["amount_cents"],
                captured_at=datetime.fromisoformat(x["captured_at"]),
                status=CaptureStatus(x["status"]),
            )
            for x in i["captures"]
        ),
        refunds=tuple(
            Refund(
                refund_id=x["refund_id"],
                amount_cents=x["amount_cents"],
                reason=x["reason"],
                status=RefundStatus(x["status"]),
                created_at=datetime.fromisoformat(x["created_at"]),
                capture_id=x.get("capture_id"),
                decided_by=x.get("decided_by"),
            )
            for x in i["refunds"]
        ),
        note=i["note"],
        prior_complaint=i["prior_complaint"],
        version=i["version"],
    )
