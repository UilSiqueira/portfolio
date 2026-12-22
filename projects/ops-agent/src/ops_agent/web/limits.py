"""The page's limits and the author's daily numbers, in the store's own table.

- Per visitor: `IP#<keyed hash of day and IP>`, 10 messages and 30 new conversations a
  day. The IP itself is never stored or logged; the hash changes every day and its item
  expires after two.
- For everyone: `SPEND#<day>`, the model's cost so far today in millionths of a dollar.
  Checked before each message and added after it, so a day spends at most the cap plus
  one message.
- For the author's panel: `STATS#<day>`, counters only (conversations, messages, visitors,
  scenarios, live or recorded, decisions, stops, the referring site). Kept 90 days.

Days are UTC. Fails closed: if the table cannot be read, no message reaches the model.
"""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from botocore.exceptions import ClientError

MESSAGES_PER_IP = 10
STARTS_PER_IP = 30
DAILY_CAP_USD = 0.10
STATS_DAYS = 90
_NAME = re.compile(r"[^a-z0-9_]")


def day_of(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


def _epoch(now: datetime, days: int) -> int:
    return int((now + timedelta(days=days)).timestamp())


def counter_name(*parts: str) -> str:
    """A safe attribute name: `persona_maria`, `ref_www_linkedin_com`."""
    return _NAME.sub("_", "_".join(parts).lower())[:60]


@dataclass(frozen=True)
class Taken:
    ok: bool
    left: int
    first_today: bool = False  # this visitor's first message of the day


class Limits:
    def __init__(
        self,
        client: Any,
        table: str,
        messages_per_ip: int = MESSAGES_PER_IP,
        starts_per_ip: int = STARTS_PER_IP,
        daily_cap_usd: float = DAILY_CAP_USD,
    ) -> None:
        self._db = client
        self._table = table
        self.messages_per_ip = messages_per_ip
        self.starts_per_ip = starts_per_ip
        self.cap_micro = round(daily_cap_usd * 1_000_000)

    # --- per visitor ------------------------------------------------------------------

    def _take(self, ip_key: str, field: str, limit: int, now: datetime) -> Taken:
        try:
            out = self._db.update_item(
                TableName=self._table,
                Key={"PK": {"S": f"IP#{ip_key}"}, "SK": {"S": "DAY"}},
                UpdateExpression="ADD #f :one SET expires_at = :exp",
                ConditionExpression="attribute_not_exists(#f) OR #f < :limit",
                ExpressionAttributeNames={"#f": field},
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":limit": {"N": str(limit)},
                    ":exp": {"N": str(_epoch(now, 2))},
                },
                ReturnValues="UPDATED_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return Taken(False, 0)
            raise
        used = int(out["Attributes"][field]["N"])
        return Taken(True, limit - used, first_today=used == 1)

    def take_message(self, ip_key: str, now: datetime) -> Taken:
        return self._take(ip_key, "messages", self.messages_per_ip, now)

    def take_start(self, ip_key: str, now: datetime) -> Taken:
        return self._take(ip_key, "starts", self.starts_per_ip, now)

    def messages_left(self, ip_key: str) -> int:
        out = self._db.get_item(
            TableName=self._table,
            Key={"PK": {"S": f"IP#{ip_key}"}, "SK": {"S": "DAY"}},
            ConsistentRead=True,
        )
        used = int(out.get("Item", {}).get("messages", {}).get("N", "0"))
        return max(0, self.messages_per_ip - used)

    # --- for everyone -----------------------------------------------------------------

    def spent_micro(self, now: datetime) -> int:
        out = self._db.get_item(
            TableName=self._table,
            Key={"PK": {"S": f"SPEND#{day_of(now)}"}, "SK": {"S": "DAY"}},
            ConsistentRead=True,
        )
        return int(out.get("Item", {}).get("micro_usd", {}).get("N", "0"))

    def under_cap(self, now: datetime) -> bool:
        return self.spent_micro(now) < self.cap_micro

    def add_spend(self, usd: float, now: datetime) -> None:
        micro = max(0, round(usd * 1_000_000))
        self._db.update_item(
            TableName=self._table,
            Key={"PK": {"S": f"SPEND#{day_of(now)}"}, "SK": {"S": "DAY"}},
            UpdateExpression="ADD micro_usd :m SET expires_at = :exp",
            ExpressionAttributeValues={
                ":m": {"N": str(micro)},
                ":exp": {"N": str(_epoch(now, 3))},
            },
        )

    # --- the author's numbers ---------------------------------------------------------

    def count(self, now: datetime, counters: dict[str, int]) -> None:
        """Adds to today's counters. Never raises: numbers must not break a visit."""
        counters = {counter_name(k): v for k, v in counters.items() if v}
        if not counters:
            return
        names = {f"#c{i}": k for i, k in enumerate(counters)}
        values: dict[str, Any] = {f":v{i}": {"N": str(v)} for i, v in enumerate(counters.values())}
        values[":exp"] = {"N": str(_epoch(now, STATS_DAYS))}
        adds = ", ".join(f"#c{i} :v{i}" for i in range(len(counters)))
        with suppress(ClientError):
            self._db.update_item(
                TableName=self._table,
                Key={"PK": {"S": f"STATS#{day_of(now)}"}, "SK": {"S": "DAY"}},
                UpdateExpression=f"ADD {adds} SET expires_at = :exp",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )

    def stats(self, now: datetime, days: int = 30) -> list[dict[str, Any]]:
        """The last `days` days of counters, newest first (the author's panel)."""
        keys = [
            {"PK": {"S": f"STATS#{day_of(now - timedelta(days=d))}"}, "SK": {"S": "DAY"}}
            for d in range(days)
        ]
        found: dict[str, dict[str, int]] = {}
        for start in range(0, len(keys), 100):
            out = self._db.batch_get_item(
                RequestItems={self._table: {"Keys": keys[start : start + 100]}}
            )
            for item in out.get("Responses", {}).get(self._table, []):
                day = item["PK"]["S"].removeprefix("STATS#")
                found[day] = {
                    k: int(v["N"]) for k, v in item.items() if "N" in v and k != "expires_at"
                }
        return [{"day": d, **found[d]} for d in sorted(found, reverse=True)]
