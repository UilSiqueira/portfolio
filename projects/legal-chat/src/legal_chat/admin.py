"""The author's panel: who used the chat and the site's visits a day (ADR-0023).

A Lambda of its own (`portfolio-legal-chat-admin`), behind its own function URL, so the
public chat's role never lists the addresses. Sign-in by a 6-digit code sent by email to
one address, the author's, kept in SSM; any other address gets the same reply and no
email, so the form does not tell who the author is. A session is a cookie for 12 hours;
the table keeps only hashes of the code and the cookie.

Routes: `GET /` (the page), `GET /admin.js`, `GET /admin.css`, `POST /api/start` (email),
`POST /api/code` (pending id and code), `GET /api/data` (the site's requests a day, the
daily numbers of the chat and of the ops agent, and the rows of `make who-tried`, which
empty since the chat opened on 2026-12-22), `POST /api/signout`.

The numbers are counters only, per UTC day: the chat's in its counter table (stats.py),
the agent's in its own table (`STATS#<day>` and `SPEND#<day>`, ops_agent/web/limits.py,
read here through DynamoDB, not by importing that project).

Items, in the access table (access.py), every one with a TTL:

- `adminsignin#<sha256(pending id)>` (10 minutes): sha256 of the code, wrong tries;
- `adminsession#<sha256(token)>` (12 hours);
- `admin-emails#<day>` (2 days): codes sent today, at most ADMIN_EMAILS_PER_DAY.

Nothing here is logged but the route, the outcome and error types: no address, no code.
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import make_msgid
from functools import lru_cache
from pathlib import Path
from typing import Any

from legal_chat.access import Refused, _code, _code_hash, _sha, normalize
from legal_chat.stats import read_days

SIGNIN_TTL = timedelta(minutes=10)
SESSION_TTL = timedelta(hours=12)
MAX_TRIES = 5
ADMIN_EMAILS_PER_DAY = 10
VISIT_DAYS = 14
COOKIE = "__Host-admin"
MAX_BODY = 4 * 1024
WEB_DIR = Path(__file__).resolve().parent / "web" / "admin"
SECURITY_HEADERS = {
    "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-robots-tag": "noindex",
}
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/admin.js": ("admin.js", "text/javascript; charset=utf-8"),
    "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
    "/admin.css": ("admin.css", "text/css; charset=utf-8"),
}


def _now() -> datetime:
    return datetime.now(UTC)


class AdminStore:
    def __init__(self, table: str, admin: Callable[[], str], client: Any = None,
                 now: Callable[[], datetime] = _now) -> None:  # fmt: skip
        self.table = table
        self._admin = admin
        self._client = client
        self._now = now

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("dynamodb")
        return self._client

    def address(self) -> str:
        """The author's address, from SSM: the only one a code is sent to."""
        return self._admin()

    def _get(self, pk: str) -> dict | None:
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": pk}},
                                    ConsistentRead=True).get("Item")  # fmt: skip
        if item and int(item["expires_at"]["N"]) <= int(self._now().timestamp()):
            return None
        return item

    def start(self, address: str) -> tuple[str, str | None]:
        """A pending id for the page, and the code to send, or None when the address is
        not the author's or today's codes are used up: the page cannot tell which."""
        pending = secrets.token_urlsafe(16)
        typed = normalize(address)
        if typed is None or not hmac.compare_digest(typed, normalize(self._admin()) or "-"):
            return pending, None
        now = self._now()
        day = now.strftime("%Y-%m-%d")
        try:
            self.client.update_item(
                TableName=self.table,
                Key={"pk": {"S": f"admin-emails#{day}"}},
                UpdateExpression="ADD n :one SET expires_at = if_not_exists(expires_at, :exp)",
                ConditionExpression="attribute_not_exists(n) OR n < :limit",
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":limit": {"N": str(ADMIN_EMAILS_PER_DAY)},
                    ":exp": {"N": str(int((now + timedelta(days=2)).timestamp()))},
                },
            )
        except Exception as error:
            if _code(error) == "ConditionalCheckFailedException":
                return pending, None
            raise
        code = f"{secrets.randbelow(1_000_000):06d}"
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": f"adminsignin#{_sha(pending)}"},
            "code_hash": {"S": _code_hash(pending, code)},
            "tries": {"N": "0"},
            "expires_at": {"N": str(int((now + SIGNIN_TTL).timestamp()))},
        })  # fmt: skip
        return pending, code

    def verify_code(self, pending: str, code: str) -> str:
        """A session token for the right code. Raises Refused: `expired`, `wrong-code`,
        `too-many-tries`."""
        pk = f"adminsignin#{_sha(pending)}"
        item = self._get(pk)
        if item is None:
            raise Refused("expired")
        if not (code.isdigit() and len(code) == 6) or not hmac.compare_digest(
            _code_hash(pending, code), item["code_hash"]["S"]
        ):
            if int(item["tries"]["N"]) + 1 >= MAX_TRIES:
                self.client.delete_item(TableName=self.table, Key={"pk": {"S": pk}})
                raise Refused("too-many-tries")
            self.client.update_item(TableName=self.table, Key={"pk": {"S": pk}},
                                    UpdateExpression="ADD tries :one",
                                    ExpressionAttributeValues={":one": {"N": "1"}})  # fmt: skip
            raise Refused("wrong-code")
        try:
            self.client.delete_item(TableName=self.table, Key={"pk": {"S": pk}},
                                    ConditionExpression="attribute_exists(pk)")  # fmt: skip
        except Exception as error:
            if _code(error) == "ConditionalCheckFailedException":
                raise Refused("expired") from None
            raise
        token = secrets.token_urlsafe(32)
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": f"adminsession#{_sha(token)}"},
            "expires_at": {"N": str(int((self._now() + SESSION_TTL).timestamp()))},
        })  # fmt: skip
        return token

    def signed_in(self, token: str) -> bool:
        return (
            bool(token)
            and len(token) <= 100
            and self._get(f"adminsession#{_sha(token)}") is not None
        )

    def sign_out(self, token: str) -> None:
        if token and len(token) <= 100:
            self.client.delete_item(TableName=self.table,
                                    Key={"pk": {"S": f"adminsession#{_sha(token)}"}})  # fmt: skip

    def visitors(self) -> list[dict]:
        """The chat's records (access.py), newest activity first: what `make who-tried`
        prints, as JSON."""
        now = int(self._now().timestamp())
        rows, start = [], {}
        while True:
            page = self.client.scan(TableName=self.table, FilterExpression="begins_with(pk, :p)",
                                    ExpressionAttributeValues={":p": {"S": "email#"}},
                                    **start)  # fmt: skip
            for item in page["Items"]:
                if int(item["expires_at"]["N"]) > now:
                    rows.append(_row(item))
            if "LastEvaluatedKey" not in page:
                break
            start = {"ExclusiveStartKey": page["LastEvaluatedKey"]}
        return sorted(rows, key=lambda r: max(r["last_sign_in_at"] or 0,
                                              r["last_question_at"] or 0,
                                              r["signed_up_at"] or 0), reverse=True)  # fmt: skip


def _number(item: dict, name: str) -> int | None:
    return int(item[name]["N"]) if name in item else None


def _row(item: dict) -> dict:
    return {
        "email": item["email"]["S"],
        "signed_up_at": _number(item, "signed_up_at"),
        "sign_ins": _number(item, "sign_ins") or 0,
        "last_sign_in_at": _number(item, "last_sign_in_at"),
        "questions": _number(item, "questions_total") or 0,
        "per_day": {
            day: int(n["N"]) for day, n in sorted(item.get("days", {}).get("M", {}).items())
        },
        "last_question_at": _number(item, "last_question_at"),
        "deleted_on": _number(item, "expires_at"),
    }


def agent_days(client: Any, table: str, now: datetime, days: int = VISIT_DAYS) -> list[dict]:
    """The ops agent's last `days` days, newest first: its counters and the model's spend
    (US$). Days with nothing are left out."""
    wanted = [(now - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(days)]
    keys = [{"PK": {"S": f"{prefix}#{day}"}, "SK": {"S": "DAY"}} for day in wanted
            for prefix in ("STATS", "SPEND")]  # fmt: skip
    found: dict[str, dict] = {}
    for start in range(0, len(keys), 100):  # BatchGetItem takes 100 keys
        pending: dict[str, Any] = {table: {"Keys": keys[start : start + 100]}}
        while pending:
            reply = client.batch_get_item(RequestItems=pending)
            for item in reply.get("Responses", {}).get(table, []):
                prefix, _, day = item["PK"]["S"].partition("#")
                numbers = {k: int(v["N"]) for k, v in item.items()
                           if "N" in v and k != "expires_at"}  # fmt: skip
                if prefix == "SPEND":
                    numbers = {"spend_usd": round(numbers.get("micro_usd", 0) / 1e6, 4)}
                found.setdefault(day, {}).update(numbers)
            pending = reply.get("UnprocessedKeys") or {}
    return [{"day": day, **found[day]} for day in wanted if day in found]


def site_visits(cloudwatch: Any, now: datetime, days: int = VISIT_DAYS) -> list[dict]:
    """Requests a UTC day to the site's CloudFront distributions (AWS/CloudFront `Requests`,
    kept in us-east-1), oldest first. Requests, not people: bots count too."""
    metrics = cloudwatch.list_metrics(Namespace="AWS/CloudFront", MetricName="Requests")["Metrics"]
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    start = end - timedelta(days=days)
    totals = {(start + timedelta(days=i)).strftime("%Y-%m-%d"): 0 for i in range(days)}
    if metrics:
        queries = [{"Id": f"m{i}", "ReturnData": True,
                    "MetricStat": {"Metric": metric, "Period": 86400, "Stat": "Sum"}}
                   for i, metric in enumerate(metrics[:20])]  # fmt: skip
        reply = cloudwatch.get_metric_data(MetricDataQueries=queries, StartTime=start, EndTime=end)
        for result in reply["MetricDataResults"]:
            for stamp, value in zip(result["Timestamps"], result["Values"], strict=True):
                day = stamp.astimezone(UTC).strftime("%Y-%m-%d")
                if day in totals:
                    totals[day] += int(value)
    return [{"day": day, "requests": n} for day, n in totals.items()]


# -- the Lambda ---------------------------------------------------------------------------

TABLE = os.environ.get("LEGAL_CHAT_ACCESS_TABLE", "").strip()
SENDER = os.environ.get("LEGAL_CHAT_CONTACT", "").strip()
GMAIL_PASSWORD_PARAMETER = os.environ.get(
    "LEGAL_CHAT_GMAIL_PASSWORD_PARAMETER", "/portfolio/access/gmail-app-password"
)
ADMIN_EMAIL_PARAMETER = os.environ.get(
    "LEGAL_CHAT_ADMIN_EMAIL_PARAMETER", "/portfolio/access/admin-email"
)
# The chat's counter table (quota.py, stats.py) and the ops agent's table; empty: not shown.
QUOTA_TABLE = os.environ.get("LEGAL_CHAT_QUOTA_TABLE", "").strip()
AGENT_TABLE = os.environ.get("OPS_AGENT_TABLE", "").strip()


@lru_cache(maxsize=1)
def store() -> AdminStore:
    from legal_chat.mailer import ssm_parameter

    return AdminStore(TABLE, lru_cache(maxsize=1)(ssm_parameter(ADMIN_EMAIL_PARAMETER)))


@lru_cache(maxsize=1)
def mailer():  # noqa: ANN201 - mailer.GmailSender
    from legal_chat.mailer import GmailSender, ssm_parameter

    return GmailSender(SENDER, ssm_parameter(GMAIL_PASSWORD_PARAMETER))


@lru_cache(maxsize=1)
def dynamodb() -> Any:
    import boto3

    return boto3.client("dynamodb")


def _numbers(name: str, read: Callable[[], list[dict]]) -> list[dict] | None:
    """One block of the panel; a failure leaves that block empty, never the page."""
    try:
        return read()
    except Exception as error:
        _log("/api/data", **{f"{name}_error": type(error).__name__})
        return None


@lru_cache(maxsize=1)
def cloudwatch() -> Any:
    import boto3

    return boto3.client("cloudwatch", region_name="us-east-1")  # CloudFront's metrics


def code_email(sender: str, to: str, code: str) -> EmailMessage:
    mail = EmailMessage()
    mail["From"] = f"Painel do portfólio <{sender}>"
    mail["To"] = to
    mail["Subject"] = "Código do painel do portfólio"
    mail["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2])
    mail["Auto-Submitted"] = "auto-generated"
    mail.set_content(
        f"Seu código para entrar no painel: {code}\n\nVale uma vez, por 10 minutos. "
        "Se não foi você que pediu, ignore: sem o código ninguém entra.\n"
    )
    return mail


def _reply(status: int, body: str, content_type: str, cookies: list[str] | None = None) -> dict:
    reply = {"statusCode": status, "body": body,
             "headers": {"content-type": content_type, "cache-control": "no-store",
                         **SECURITY_HEADERS}}  # fmt: skip
    if cookies:
        reply["cookies"] = cookies
    return reply


def _json(status: int, data: dict, cookies: list[str] | None = None) -> dict:
    return _reply(status, json.dumps(data, ensure_ascii=False), "application/json", cookies)


def _cookie(event: dict) -> str:
    cookies = event.get("cookies") or [(event.get("headers") or {}).get("cookie", "")]
    for line in cookies:
        for part in line.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                return value
    return ""


def _session_cookie(token: str, max_age: int) -> str:
    return f"{COOKIE}={token}; Path=/; Max-Age={max_age}; Secure; HttpOnly; SameSite=Strict"


def _data(event: dict) -> dict | None:
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8", errors="replace")
    if len(body.encode("utf-8")) > MAX_BODY:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _log(path: str, **fields: object) -> None:
    print(json.dumps({"event": "admin", "path": path, **fields}))


def _post(event: dict, path: str) -> dict:
    headers = event.get("headers") or {}
    if not headers.get("content-type", "").startswith("application/json"):
        return _json(415, {"error": "expected JSON"})
    data = _data(event)
    if data is None:
        return _json(400, {"error": "expected a JSON object"})
    admin = store()
    if path == "/api/start":
        pending, code = admin.start(str(data.get("email", "")))
        if code is not None:
            mailer().deliver(code_email(SENDER, admin.address(), code))
        _log(path, sent=code is not None)
        return _json(200, {"pending": pending})
    if path == "/api/code":
        pending, code = data.get("pending"), data.get("code")
        if not (isinstance(pending, str) and isinstance(code, str)) or len(pending) > 64:
            return _json(400, {"error": "expected pending and code"})
        token = admin.verify_code(pending, code.strip())
        _log(path, signed_in=True)
        return _json(200, {"signed_in": True},
                     [_session_cookie(token, int(SESSION_TTL.total_seconds()))])  # fmt: skip
    if path == "/api/signout":
        admin.sign_out(_cookie(event))
        return _json(200, {"signed_in": False}, [_session_cookie("", 0)])
    return _json(404, {"error": "not-found"})


def handler(event: dict, context: object = None) -> dict:
    http = event.get("requestContext", {}).get("http", {})
    method, path = http.get("method", "GET"), event.get("rawPath", "/")
    try:
        if method in ("GET", "HEAD") and path in STATIC:
            name, content_type = STATIC[path]
            return _reply(200, (WEB_DIR / name).read_text("utf-8"), content_type)
        if method == "GET" and path == "/api/data":
            if not store().signed_in(_cookie(event)):
                return _json(401, {"error": "no-session"})
            now = _now()
            visits = _numbers("visits", lambda: site_visits(cloudwatch(), now))
            chat = _numbers("chat", lambda: read_days(dynamodb(), QUOTA_TABLE, now, VISIT_DAYS)
                            if QUOTA_TABLE else [])  # fmt: skip
            agent = _numbers("agent", lambda: agent_days(dynamodb(), AGENT_TABLE, now)
                             if AGENT_TABLE else [])  # fmt: skip
            return _json(200, {"visitors": store().visitors(), "visits": visits,
                               "chat": chat, "agent": agent,
                               "now": int(now.timestamp())})  # fmt: skip
        if method == "POST" and path.startswith("/api/"):
            return _post(event, path)
        return _json(404, {"error": "not-found"})
    except Refused as refused:
        _log(path, refused=refused.reason)
        return _json(401, {"error": refused.reason})
    except Exception as error:  # never the address, the code or a trace
        print(json.dumps({"event": "error", "type": type(error).__name__, "path": path}))
        return _json(503, {"error": "unavailable"})
