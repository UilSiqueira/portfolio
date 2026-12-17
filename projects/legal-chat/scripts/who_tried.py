"""Who tried the chat (ADR-0022): a read-only scan of the access table, printed in the
terminal: sign-up, sign-ins, questions in all and per day. Run with `make who-tried`
(aws login).

Only the author runs this, on their own machine; nothing is written anywhere. The
records delete themselves 7 days after their last use (TTL); an expired record not yet
removed is left out.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import boto3

TABLE = os.environ.get("LEGAL_CHAT_ACCESS_TABLE", "portfolio-legal-chat-access")
REGION = "us-east-2"
ZONE = ZoneInfo("America/Sao_Paulo")


def when(item: dict, name: str) -> str:
    if name not in item:
        return "-"
    moment = datetime.fromtimestamp(int(item[name]["N"]), UTC).astimezone(ZONE)
    return moment.strftime("%d/%m %H:%M")


def per_day(item: dict) -> str:
    """Questions per day, oldest first: `16/12:3 17/12:10`."""
    days = sorted(item.get("days", {}).get("M", {}).items())
    return " ".join(f"{d[8:10]}/{d[5:7]}:{n['N']}" for d, n in days) or "-"


def records(client) -> list[dict]:
    now = int(datetime.now(UTC).timestamp())
    found, start = [], {}
    while True:
        page = client.scan(TableName=TABLE, FilterExpression="begins_with(pk, :p)",
                           ExpressionAttributeValues={":p": {"S": "email#"}}, **start)  # fmt: skip
        found += [item for item in page["Items"] if int(item["expires_at"]["N"]) > now]
        if "LastEvaluatedKey" not in page:
            return sorted(found, key=lambda item: int(item["signed_up_at"]["N"]))
        start = {"ExclusiveStartKey": page["LastEvaluatedKey"]}


def main() -> None:
    rows = records(boto3.client("dynamodb", region_name=REGION))
    if not rows:
        print("No one in the last 7 days of use.")
        return
    header = ("email", "signed up", "sign-ins", "last sign-in", "questions", "per day",
              "last question", "deleted on")  # fmt: skip
    table = [header] + [
        (item["email"]["S"], when(item, "signed_up_at"), item.get("sign_ins", {}).get("N", "0"),
         when(item, "last_sign_in_at"), item.get("questions_total", {}).get("N", "0"),
         per_day(item), when(item, "last_question_at"), when(item, "expires_at"))
        for item in rows
    ]  # fmt: skip
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    for row in table:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)))
    print(f"\n{len(rows)} address(es); times in {ZONE.key}.", file=sys.stderr)


if __name__ == "__main__":
    main()
