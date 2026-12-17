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
