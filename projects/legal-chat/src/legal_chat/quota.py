"""A global ceiling on model calls per UTC day, taken before each call.

Threat model T9 (docs/security/threat-model-legal-chat.md, section 5): once Claude answers
on the public URL, each call costs orders of magnitude more than a search, so the number of
calls a day must be bounded by the app, not only by the budget alerts (which lag by hours).

One DynamoDB item per day holds the count. `take()` adds one with a conditional update, so
concurrent instances never let more than `limit` calls through. The item expires through
TTL two days later.

- **Fails closed:** if DynamoDB cannot be reached, the call is not made and the answer
  falls back to "sources only".
- **Remembers a full day:** once an instance sees the ceiling reached, it stops writing
  until the next UTC day. A refused conditional write still costs a write, so without this
  a flood after the ceiling would turn the counter itself into the cost.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

KEEP = timedelta(days=2)


def _today() -> datetime:
    return datetime.now(UTC)


class DailyCap:
    def __init__(self, table: str, limit: int, client: Any = None,
                 now: Callable[[], datetime] = _today) -> None:  # fmt: skip
        if limit < 0:
            raise ValueError("limit must be zero or more")
        self.table = table
        self.limit = limit
        self._client = client
        self._now = now
        self._full_day: str | None = None

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3  # in the Lambda runtime; locally with the bedrock group

            self._client = boto3.client("dynamodb")
        return self._client

    def take(self) -> str | None:
        """Take one call from today's allowance. None if allowed, else why not."""
        now = self._now()
        day = now.strftime("%Y-%m-%d")
        if self._full_day == day or self.limit == 0:
            return "daily-cap"
        expires = int((now + KEEP).timestamp())
        try:
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": f"model-calls#{day}"}},
                UpdateExpression="ADD calls :one SET expires_at = if_not_exists(expires_at, :exp)",
                ConditionExpression="attribute_not_exists(calls) OR calls < :limit",
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":limit": {"N": str(self.limit)},
                    ":exp": {"N": str(expires)},
                },
            )
        except Exception as error:  # botocore's ClientError carries the code; nothing else
            code = getattr(error, "response", {}).get("Error", {}).get("Code")
            if code == "ConditionalCheckFailedException":
                self._full_day = day
                return "daily-cap"
            return "cap-unavailable"
        return None


VISITOR_QUESTIONS = 10  # questions a visitor gets from the model per UTC day (ADR-0022 update)


class VisitorQuota:
    """Questions per visitor per UTC day, with the chat open to everyone (ADR-0022, updated
    2026-12-22: the email sign-in replaced by this).

    The visitor is an HMAC of the day and the IP, under the key of `/portfolio/access/
    hash-key`: the IP itself is never stored, and the day is part of the HMAC, so the same
    IP gets a new id each day. One item per visitor and day in the counter table, with a TTL
    of two days. A question takes one before the global daily cap (`DailyCap`); one the
    cap refuses is given back.

    Fails closed, like the cap: no DynamoDB, no model call ("sources only").
    """

    def __init__(self, table: str, limit: int, key: Callable[[], bytes], client: Any = None,
                 now: Callable[[], datetime] = _today,
                 on_new_visitor: Callable[[], None] | None = None) -> None:  # fmt: skip
        if limit < 0:
            raise ValueError("limit must be zero or more")
        self.table = table
        self.limit = limit
        self._key = key
        self._client = client
        self._now = now
        self._on_new_visitor = on_new_visitor  # the panel's count of visitors a day

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("dynamodb")
        return self._client

    def visitor(self, ip: str, day: str) -> str:
        import hmac

        return hmac.new(self._key(), f"{day}|{ip}".encode(), "sha256").hexdigest()[:32]

    def _item(self, ip: str) -> tuple[dict, int]:
        now = self._now()
        day = now.strftime("%Y-%m-%d")
        key = {"pk": {"S": f"visitor#{day}#{self.visitor(ip, day)}"}}
        return key, int((now + KEEP).timestamp())

    def take(self, ip: str) -> str | None:
        """One of the visitor's questions for today. None if allowed, else why not."""
        if self.limit == 0:
            return "visitor-limit"
        try:
            key, expires = self._item(ip)
            reply = self.client.update_item(
                TableName=self.table,
                Key=key,
                ReturnValues="UPDATED_NEW",
                UpdateExpression="ADD questions :one "
                "SET expires_at = if_not_exists(expires_at, :exp)",
                ConditionExpression="attribute_not_exists(questions) OR questions < :limit",
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":limit": {"N": str(self.limit)},
                    ":exp": {"N": str(expires)},
                },
            )
        except Exception as error:
            code = getattr(error, "response", {}).get("Error", {}).get("Code")
            return (
                "visitor-limit" if code == "ConditionalCheckFailedException" else "cap-unavailable"
            )
        asked = reply.get("Attributes", {}).get("questions", {}).get("N")
        if self._on_new_visitor and asked == "1":
            self._on_new_visitor()
        return None

    def give_back(self, ip: str) -> None:
        """Returns a question taken for a call the daily cap refused; best effort."""
        try:
            key, _ = self._item(ip)
            self.client.update_item(
                TableName=self.table,
                Key=key,
                UpdateExpression="ADD questions :minus",
                ConditionExpression="questions > :zero",
                ExpressionAttributeValues={":minus": {"N": "-1"}, ":zero": {"N": "0"}},
            )
        except Exception:  # noqa: BLE001, S110 - a lost give-back costs the visitor one question
            pass
