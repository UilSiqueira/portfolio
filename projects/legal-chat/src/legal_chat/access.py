"""Sign-in by email and the per-address quota (ADR-0022, PLAN section 1).

A visitor types an address and ticks the transfer checkbox; the page gets a pending id and
the address gets an email with a 6-digit code and a link. Either one, used once within 15
minutes, opens a session. The first sign-in opens a window of 24 hours with 10 questions;
the session ends with the window. After it, a new code opens a new window with 10 more.
Each signed-in question that reaches the answer model takes one of the window's 10, before
the global daily cap (quota.py).

The record also keeps the history the author reads with `make who-tried`: sign-ins,
questions in all and per day. It lives 7 days after the last use.

One DynamoDB table, keyed by `pk`, every item with a TTL in `expires_at`:

- `email#<address>` (7 days after the last sign-in or question): the address, the
  sign-up, consent and notice version, the first and last sign-in, the window's start and
  its questions, the sign-ins and questions in all and per day, the last question, the
  sends of the day;
- `signin#<sha256(pending id)>` (15 minutes, deleted when used): the address, sha256 of
  the code (with the pending id) and of the link secret, the wrong tries;
- `session#<sha256(token)>` (until the window ends): the address;
- `ip#<hmac(day and IP)>` (1 day): sign-ups from that IP today;
- `used#<hmac(mailbox)>` (until the window ends): the window's start and questions, left
  by "Apagar meus dados" so that deleting does not give 10 new questions;
- `emails#<day>` (2 days): emails sent today, all visitors.

What the table never holds: the code, the link secret, the cookie, the IP, and after
"Apagar meus dados" the address. TTL deletes within a few days of `expires_at`, so every
read also checks it: an expired item counts as absent. The address is never logged.

Fails closed: if DynamoDB cannot be reached, nobody signs in and no question takes the
model.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

QUESTIONS = 10  # per address and WINDOW (ADR-0022)
WINDOW = timedelta(hours=24)  # from the sign-in that opens it
KEEP_EMAIL = timedelta(days=7)  # after the last sign-in or question
SIGNIN_TTL = timedelta(minutes=15)
SESSION_TTL = timedelta(hours=24)
MAX_TRIES = 5  # wrong codes before the pending sign-in is dropped
RESEND_AFTER = timedelta(minutes=1)
SENDS_PER_ADDRESS = 5  # emails a day to one address
SIGNUPS_PER_IP = 5  # emails a day asked from one IP
EMAILS_PER_DAY = 150  # all visitors; Gmail allows about 500
NOTICE = "access-v1"  # the version of the notice shown next to the form
MAX_EMAIL = 254
# A plain address: no quotes, comments or IP literals; enough for a sign-up form.
EMAIL = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
                   r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")  # fmt: skip
GMAIL = ("gmail.com", "googlemail.com")


def normalize(address: str) -> str | None:
    """The address as typed, trimmed and lowercased, or None if it is not one."""
    address = address.strip().lower()
    if len(address) > MAX_EMAIL or not EMAIL.match(address):
        return None
    return address


def mailbox(address: str) -> str:
    """The key of the quota: one mailbox, however it is spelled. `+tags` are dropped
    everywhere; Gmail also ignores dots and has two domains."""
    local, _, domain = address.strip().lower().partition("@")
    local = local.split("+", 1)[0]
    if domain in GMAIL:
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _code_hash(pending: str, code: str) -> str:
    return _sha(f"{pending}:{code}")


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Started:
    """A sign-in waiting for its code or link: the pending id goes to the page; the code
    and the link token go only in the email."""

    pending: str
    code: str
    token: str  # `<pending>.<secret>`, in the link's fragment
    address: str


@dataclass(frozen=True)
class Usage:
    address: str
    questions_left: int
    window_ends_at: int  # Unix seconds: the session ends; a new code gives 10 more
    expires_at: int  # Unix seconds: when the record is deleted, if not used again


class Refused(Exception):
    """Why a sign-in step was refused; the reason is a short code the page translates."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _window_start(record: dict, now: int) -> int | None:
    """The start of the record's open window, or None if there is none (never signed in,
    or 24 hours passed)."""
    start = record.get("window_start")
    if start is None or int(start["N"]) + WINDOW.total_seconds() <= now:
        return None
    return int(start["N"])


def _code(error: Exception) -> str | None:
    return getattr(error, "response", {}).get("Error", {}).get("Code")


class AccessStore:
    def __init__(self, table: str, hash_key: Callable[[], bytes], client: Any = None,
                 now: Callable[[], datetime] = _now) -> None:  # fmt: skip
        self.table = table
        self._hash_key = hash_key
        self._client = client
        self._now = now

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("dynamodb")
        return self._client

    # -- items -----------------------------------------------------------------------

    def _hash(self, text: str) -> str:
        """A keyed hash (HMAC-SHA256, key in SSM): without the key, a table dump cannot
        be matched to an IP or an address by guessing."""
        return hmac.new(self._hash_key(), text.encode(), "sha256").hexdigest()

    def _get(self, pk: str) -> dict | None:
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": pk}},
                                    ConsistentRead=True).get("Item")  # fmt: skip
        if item and int(item["expires_at"]["N"]) <= int(self._now().timestamp()):
            return None  # expired, not yet removed by TTL
        return item

    def _count(self, pk: str, limit: int, keep: timedelta, reason: str) -> None:
        """Add one to a daily counter, refused at `limit`."""
        expires = int((self._now() + keep).timestamp())
        try:
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": pk}},
                UpdateExpression="ADD n :one SET expires_at = if_not_exists(expires_at, :exp)",
                ConditionExpression="attribute_not_exists(n) OR n < :limit",
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":limit": {"N": str(limit)},
                    ":exp": {"N": str(expires)},
                },  # fmt: skip
            )
        except Exception as error:
            if _code(error) == "ConditionalCheckFailedException":
                raise Refused(reason) from None
            raise

    # -- sign-up and sign-in ---------------------------------------------------------

    def start(self, address: str, ip: str) -> Started:
        """Record the sign-up and a pending sign-in, within the caps; the caller sends the
        email. Raises Refused: `too-soon`, `address-limit`, `ip-limit`, `daily-limit`."""
        now = self._now()
        day = now.strftime("%Y-%m-%d")
        key = mailbox(address)
        record = self._get(f"email#{key}")
        sent_at = int(record["last_sent_at"]["N"]) if record and "last_sent_at" in record else 0
        if now.timestamp() - sent_at < RESEND_AFTER.total_seconds():
            raise Refused("too-soon")
        today = record is not None and record.get("sends_day", {}).get("S") == day
        sends = int(record["sends"]["N"]) if today else 0
        if sends >= SENDS_PER_ADDRESS:
            raise Refused("address-limit")
        self._count(f"ip#{self._hash(f'ip|{day}|{ip}')}", SIGNUPS_PER_IP, timedelta(days=1),
                    "ip-limit")  # fmt: skip
        self._count(f"emails#{day}", EMAILS_PER_DAY, timedelta(days=2), "daily-limit")

        stamp = int(now.timestamp())
        if record is None:  # new, or expired and not yet removed: a fresh record
            item = {
                "pk": {"S": f"email#{key}"},
                "email": {"S": address},
                "signed_up_at": {"N": str(stamp)},
                "questions_used": {"N": "0"},
                "questions_total": {"N": "0"},
                "sign_ins": {"N": "0"},
                "days": {"M": {}},
                "expires_at": {"N": str(int((now + KEEP_EMAIL).timestamp()))},
            }
            # After "Apagar meus dados", the same mailbox comes back to the window it had
            # left, with its questions used, until that window ends (the `used#` marker).
            if used := self._get(f"used#{self._hash(f'mailbox|{key}')}"):
                item |= {"window_start": used["window_start"],
                         "questions_used": used["questions_used"]}  # fmt: skip
            self.client.put_item(TableName=self.table, Item=item)
        self.client.update_item(
            TableName=self.table,
            Key={"pk": {"S": f"email#{key}"}},
            UpdateExpression="SET consent_at = :now, notice = :notice, last_sent_at = :now, "
            "sends_day = :day, sends = :sends",
            ExpressionAttributeValues={":now": {"N": str(stamp)}, ":notice": {"S": NOTICE},
                                       ":day": {"S": day}, ":sends": {"N": str(sends + 1)}},
        )  # fmt: skip

        pending, secret = secrets.token_urlsafe(16), secrets.token_urlsafe(24)
        code = f"{secrets.randbelow(1_000_000):06d}"
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": f"signin#{_sha(pending)}"},
            "email_key": {"S": key},
            "code_hash": {"S": _code_hash(pending, code)},
            "link_hash": {"S": _sha(secret)},
            "tries": {"N": "0"},
            "expires_at": {"N": str(int((now + SIGNIN_TTL).timestamp()))},
        })  # fmt: skip
        return Started(pending, code, f"{pending}.{secret}", address)

    def verify_code(self, pending: str, code: str) -> str:
        """A new session token for the right code. Raises Refused: `expired`, `wrong-code`
        (with tries left) or `too-many-tries`."""
        pk = f"signin#{_sha(pending)}"
        item = self._get(pk)
        if item is None:
            raise Refused("expired")
        if not (code.isdigit() and len(code) == 6) or not hmac.compare_digest(
            _code_hash(pending, code), item["code_hash"]["S"]
        ):
            tries = int(item["tries"]["N"]) + 1
            if tries >= MAX_TRIES:
                self.client.delete_item(TableName=self.table, Key={"pk": {"S": pk}})
                raise Refused("too-many-tries")
            self.client.update_item(TableName=self.table, Key={"pk": {"S": pk}},
                                    UpdateExpression="ADD tries :one",
                                    ExpressionAttributeValues={":one": {"N": "1"}})  # fmt: skip
            raise Refused("wrong-code")
        return self._open(pk, item)

    def verify_link(self, token: str) -> str:
        """A new session token for a valid link token. Raises Refused(`expired`)."""
        pending, _, secret = token.partition(".")
        pk = f"signin#{_sha(pending)}"
        item = self._get(pk) if pending and secret else None
        if item is None or not hmac.compare_digest(_sha(secret), item["link_hash"]["S"]):
            raise Refused("expired")
        return self._open(pk, item)

    def _open(self, pk: str, item: dict) -> str:
        """Spend the pending sign-in (once: the delete is conditional) and open a session."""
        try:
            self.client.delete_item(TableName=self.table, Key={"pk": {"S": pk}},
                                    ConditionExpression="attribute_exists(pk)")  # fmt: skip
        except Exception as error:
            if _code(error) == "ConditionalCheckFailedException":
                raise Refused("expired") from None
            raise
        now = self._now()
        stamp = int(now.timestamp())
        key = item["email_key"]["S"]
        record = self._get(f"email#{key}")
        if record is None:  # deleted ("Apagar meus dados") while the email waited
            raise Refused("expired")
        start = _window_start(record, stamp)
        new_window = start is None
        if new_window:
            start = stamp
        try:
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": f"email#{key}"}},
                UpdateExpression="SET verified_at = if_not_exists(verified_at, :now), "
                "last_sign_in_at = :now, expires_at = :keep"
                + (", window_start = :now, questions_used = :zero" if new_window else "")
                + " ADD sign_ins :one",
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeValues={
                    ":now": {"N": str(stamp)},
                    ":keep": {"N": str(int((now + KEEP_EMAIL).timestamp()))},
                    ":one": {"N": "1"},
                    **({":zero": {"N": "0"}} if new_window else {}),
                },
            )
        except Exception as error:  # deleted in the meantime
            if _code(error) == "ConditionalCheckFailedException":
                raise Refused("expired") from None
            raise
        token = secrets.token_urlsafe(32)
        ends = min(start + int(WINDOW.total_seconds()), int((now + SESSION_TTL).timestamp()))
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": f"session#{_sha(token)}"},
            "email_key": {"S": key},
            "expires_at": {"N": str(ends)},
        })  # fmt: skip
        return token

    # -- sessions ----------------------------------------------------------------------

    def session(self, token: str) -> str | None:
        """The mailbox key of a live session, or None. The session ends with its record."""
        if not token or len(token) > 100:
            return None
        item = self._get(f"session#{_sha(token)}")
        if item is None:
            return None
        key = item["email_key"]["S"]
        return key if self._get(f"email#{key}") is not None else None

    def usage(self, key: str) -> Usage | None:
        item = self._get(f"email#{key}")
        if item is None:
            return None
        now = int(self._now().timestamp())
        start = _window_start(item, now)
        used = int(item.get("questions_used", {}).get("N", "0")) if start is not None else QUESTIONS
        ends = start + int(WINDOW.total_seconds()) if start is not None else now
        return Usage(item["email"]["S"], max(QUESTIONS - used, 0), ends,
                     int(item["expires_at"]["N"]))  # fmt: skip

    def take_question(self, key: str) -> str | None:
        """Take one question from the window's 10, and count it in the history. None if
        taken, else why not."""
        moment = self._now()
        now = int(moment.timestamp())
        try:
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": f"email#{key}"}},
                UpdateExpression="ADD questions_used :one, questions_total :one "
                "SET last_question_at = :now, expires_at = :keep, "
                "days.#day = if_not_exists(days.#day, :zero) + :one",
                ConditionExpression="attribute_exists(pk) AND expires_at > :now "
                "AND window_start > :since AND questions_used < :limit",
                ExpressionAttributeNames={"#day": moment.strftime("%Y-%m-%d")},
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":zero": {"N": "0"},
                    ":now": {"N": str(now)},
                    ":since": {"N": str(now - int(WINDOW.total_seconds()))},
                    ":keep": {"N": str(int((moment + KEEP_EMAIL).timestamp()))},
                    ":limit": {"N": str(QUESTIONS)},
                },  # fmt: skip
            )
        except Exception as error:
            if _code(error) == "ConditionalCheckFailedException":
                return "email-quota"
            return "access-unavailable"
        return None

    def give_back(self, key: str) -> None:
        """Return a question taken for a model call that the daily cap then refused."""
        with suppress(Exception):  # a lost question, not an error to show
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": f"email#{key}"}},
                UpdateExpression="ADD questions_used :minus, questions_total :minus "
                "SET days.#day = days.#day + :minus",
                ConditionExpression="attribute_exists(pk) AND questions_used > :zero "
                "AND days.#day > :zero",
                ExpressionAttributeNames={"#day": self._now().strftime("%Y-%m-%d")},
                ExpressionAttributeValues={":minus": {"N": "-1"}, ":zero": {"N": "0"}},
            )

    def sign_out(self, token: str) -> None:
        if token and len(token) <= 100:
            self.client.delete_item(TableName=self.table,
                                    Key={"pk": {"S": f"session#{_sha(token)}"}})  # fmt: skip

    def delete(self, key: str, token: str) -> None:
        """ "Apagar meus dados": the record goes now, and with it every session of the
        address (a session is valid only while the record exists), and the history. What
        stays, until the current window ends, is a keyed hash of the mailbox with the
        window's start and questions: without it, deleting would give 10 new questions."""
        record = self._get(f"email#{key}")
        now = int(self._now().timestamp())
        if record is not None and (start := _window_start(record, now)) is not None:
            self.client.put_item(TableName=self.table, Item={
                "pk": {"S": f"used#{self._hash(f'mailbox|{key}')}"},
                "window_start": {"N": str(start)},
                "questions_used": record.get("questions_used", {"N": "0"}),
                "expires_at": {"N": str(start + int(WINDOW.total_seconds()))},
            })  # fmt: skip
        self.client.delete_item(TableName=self.table, Key={"pk": {"S": f"email#{key}"}})
        self.sign_out(token)


def per_question(take: Callable[[], str | None], give_back: Callable[[], None],
                 cap: Callable[[], str | None]) -> Callable[[], str | None]:  # fmt: skip
    """`allow_model` for one signed-in question: the first model call takes one of the
    address's questions, then the daily cap; later calls (the grounding check) only the
    cap. A question taken for a call the cap refuses is given back."""
    taken = False

    def allow() -> str | None:
        nonlocal taken
        if not taken:
            if refused := take():
                return refused
            taken = True
            if refused := cap():
                give_back()
                return refused
            return None
        return cap()

    return allow
