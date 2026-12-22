"""Daily counters of the chat for the author's panel (ADR-0023, updated 2026-12-22).

One item per UTC day in the counter table (quota.py's), `stats#<day>`, kept 90 days:
questions, answers by kind (written, sources only, refused), why an answer was sources
only, the language, and visitors (a visitor's first question of the day, from
quota.VisitorQuota). Numbers only: no question, no IP, no hash, nothing per person.

Never raises: a counter must not break an answer.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

KEEP = timedelta(days=90)
_NAME = re.compile(r"[^a-z0-9_]")


def counter_name(*parts: str) -> str:
    """A safe attribute name: `reason_visitor_limit`, `kind_sources_only`."""
    return _NAME.sub("_", "_".join(parts).lower())[:60]


def _today() -> datetime:
    return datetime.now(UTC)


def answer_counters(kind: str, reason: str | None, lang: str) -> dict[str, int]:
    """What one answer adds to the day."""
    counters = {"questions": 1, counter_name("kind", kind): 1, counter_name("lang", lang): 1}
    if reason:
        counters[counter_name("reason", reason.split(":", 1)[0])] = 1
    return counters


class DailyStats:
    def __init__(self, table: str, client: Any = None,
                 now: Callable[[], datetime] = _today) -> None:  # fmt: skip
        self.table = table
        self._client = client
        self._now = now

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("dynamodb")
        return self._client

    def add(self, counters: dict[str, int]) -> None:
        counters = {counter_name(k): v for k, v in counters.items() if v}
        if not counters:
            return
        now = self._now()
        names = {f"#c{i}": k for i, k in enumerate(counters)}
        values = {f":v{i}": {"N": str(v)} for i, v in enumerate(counters.values())}
        values[":exp"] = {"N": str(int((now + KEEP).timestamp()))}
        adds = ", ".join(f"#c{i} :v{i}" for i in range(len(counters)))
        with suppress(Exception):  # numbers never break an answer
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": f"stats#{now.strftime('%Y-%m-%d')}"}},
                UpdateExpression=f"ADD {adds} SET expires_at = :exp",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )


def read_days(client: Any, table: str, now: datetime, days: int = 30) -> list[dict[str, Any]]:
    """The chat's last `days` days, newest first: its counters and the model calls of the
    daily cap (`model-calls#<day>`, quota.DailyCap). Days with nothing are left out."""
    wanted = [(now - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(days)]
    keys = [{"pk": {"S": f"{prefix}#{day}"}} for day in wanted
            for prefix in ("stats", "model-calls")]  # fmt: skip
    found: dict[str, dict[str, int]] = {}
    for start in range(0, len(keys), 100):  # BatchGetItem takes 100 keys
        pending: dict[str, Any] = {table: {"Keys": keys[start : start + 100]}}
        while pending:
            reply = client.batch_get_item(RequestItems=pending)
            for item in reply.get("Responses", {}).get(table, []):
                prefix, _, day = item["pk"]["S"].partition("#")
                numbers = {k: int(v["N"]) for k, v in item.items()
                           if "N" in v and k != "expires_at"}  # fmt: skip
                if prefix == "model-calls":
                    numbers = {"model_calls": numbers.get("calls", 0)}
                found.setdefault(day, {}).update(numbers)
            pending = reply.get("UnprocessedKeys") or {}
    return [{"day": day, **found[day]} for day in wanted if day in found]
