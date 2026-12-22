"""The agent's page and API on one Lambda behind a Function URL.

    GET  /                the page (and /app.js, /app.css, /recordings.json)
    GET  /api/catalog     personas and ready-made cases
    GET  /api/status      messages left for this visitor today; whether the model is on
    POST /api/start       a new demo session: a fresh copy of the store, a signed token
    POST /api/message     one customer message through the agent's loop
    POST /api/recorded    counts a recording played (the limit was used up)

No sign-in. Each visitor has 10 messages a day, counted by a keyed hash of the IP, and
every message checks today's spend against the cap before the model is called
(limits.py). The conversation travels with the page, signed (signing.py): the server keeps
the store's copy for the session, the audit of its decisions and counters, never the
customer's words. Logs say what the agent did, not what anyone wrote.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Any

from ops_agent.agent.loop import DEFAULT_BUDGETS, Budgets, Stop, run_turn
from ops_agent.agent.model import Model
from ops_agent.agent.tools import Toolbox
from ops_agent.clock import Clock, system_clock
from ops_agent.dynamodb import DynamoDBGateway
from ops_agent.gateway import OrderGateway
from ops_agent.pricing import cost_usd
from ops_agent.seed import seed_session
from ops_agent.service import SessionContext, SupportService
from ops_agent.web.limits import Limits, counter_name
from ops_agent.web.scenarios import BY_ID, PERSONA_IDS, catalog
from ops_agent.web.signing import BadSignature, Session, Signer

WEB_DIR = Path(__file__).parent / "static"
PROJECT_DIR = Path(__file__).resolve().parents[3]
MAX_TEXT = 500
MAX_TURNS = 6  # customer messages in one conversation

# The Lambda times out at 90 s, and a turn cut off there would leave its spend uncounted.
# No new model call after 30 s; one call is at most 2 attempts of 5 s connect + 20 s read,
# so a turn ends by about 80 s. gpt-oss-120b's turns take 5 s at p95 (ADR-0024).
WEB_BUDGETS = replace(DEFAULT_BUDGETS, max_seconds=30)
MODEL_READ_TIMEOUT = 20
MODEL_ATTEMPTS = 2
SECURITY_HEADERS = {
    "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}
# The page's language, said to the model: the store's data is in Portuguese, so "the
# language of the customer's last message" (the prompt) alone drew Portuguese answers to
# English messages (the recordings, 2026-12-22).
REPLY_LANGUAGE = {
    "pt": "\n\nThe customer's page is in Portuguese: answer in Brazilian Portuguese.\n",
    "en": "\n\nThe customer's page is in English: answer in English, even though the"
    " store's data (product names, notes) is in Portuguese.\n",
}
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/format.js": ("format.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/recordings.json": ("recordings.json", "application/json"),
}
_HOST = re.compile(r"^[a-z0-9.-]{1,60}$")


def _reply(status: int, body: str, content_type: str, cache: str = "no-store") -> dict:
    headers = {"content-type": content_type, "cache-control": cache, **SECURITY_HEADERS}
    return {"statusCode": status, "headers": headers, "body": body}


def _json(status: int, data: dict[str, Any]) -> dict:
    return _reply(status, json.dumps(data, ensure_ascii=False), "application/json")


def _body(event: dict) -> dict[str, Any] | None:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8", "replace")
    if len(raw) > 500_000:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _lang(value: object) -> str:
    return "en" if value == "en" else "pt"


def _ref(value: object) -> str:
    """The referring site's host name only, for the author's counters."""
    host = value.strip().lower().removeprefix("www.") if isinstance(value, str) else ""
    if not host:
        return "direct"
    return host if _HOST.match(host) else "other"


def _orders(gateway: OrderGateway, session_id: str, persona: str) -> list[dict[str, Any]]:
    """The persona's orders as the side panel shows them, after the turn."""
    return [
        {
            "order_id": o.order_id,
            "status": o.status.value,
            "items_pt": [i.name_pt for i in o.items],
            "items_en": [i.name_en for i in o.items],
            "total_cents": o.total_cents,
            "refunds": [
                {
                    "capture_id": r.capture_id,
                    "status": r.status.value,
                    "amount_cents": r.amount_cents,
                }
                for r in o.refunds
            ],  # fmt: skip
        }
        for o in gateway.list_orders(session_id, persona)
    ]


@dataclass
class App:
    gateway: OrderGateway
    limits: Limits
    signer: Signer
    model: Model | None  # None: recordings only
    prompt: str
    clock: Clock = system_clock
    budgets: Budgets = field(default=WEB_BUDGETS)
    contact: str = ""  # the data-protection contact shown in the footer

    def _now(self) -> datetime:
        return self.clock()

    def _ip_key(self, event: dict, now: datetime) -> str:
        ip = event.get("requestContext", {}).get("http", {}).get("sourceIp", "") or "unknown"
        return self.signer.ip_key(now.strftime("%Y-%m-%d"), ip)

    def page(self) -> str:
        """The page, with the data-protection contact filled in server-side (or left out)."""
        page = (WEB_DIR / "index.html").read_text("utf-8")
        if not self.contact:
            return page
        address = escape(self.contact)
        footer = (
            '<p><span data-i18n="contact">Dúvidas ou pedidos sobre seus dados:</span> '
            f'<a href="mailto:{address}">{address}</a></p>'
        )
        return page.replace("<!--contact-->", footer)

    def live(self, now: datetime) -> bool:
        return self.model is not None and self.limits.under_cap(now)

    # --- routes -----------------------------------------------------------------------

    def status(self, event: dict) -> dict:
        now = self._now()
        left = self.limits.messages_left(self._ip_key(event, now))
        live = self.live(now)
        reason = None if live else ("cap" if self.model else "off")
        return _json(200, {"left": left, "live": live, "reason": reason, "max_turns": MAX_TURNS})

    def start(self, event: dict) -> dict:
        data = _body(event)
        if data is None:
            return _json(400, {"error": "bad-request"})
        persona, scenario = data.get("persona"), data.get("scenario")
        if scenario is not None and scenario not in BY_ID:
            return _json(400, {"error": "unknown-scenario"})
        if scenario is not None:
            persona = BY_ID[scenario].persona
        if persona not in PERSONA_IDS:
            return _json(400, {"error": "unknown-persona"})
        now = self._now()
        ip_key = self._ip_key(event, now)
        if not self.live(now):
            return _json(200, {"live": False, "reason": "cap" if self.model else "off"})
        if self.limits.messages_left(ip_key) <= 0:
            return _json(200, {"live": False, "reason": "visitor"})
        if not self.limits.take_start(ip_key, now).ok:
            return _json(200, {"live": False, "reason": "visitor"})

        session_id = "w-" + secrets.token_hex(12)
        expires_at = seed_session(self.gateway, session_id, now)
        token = self.signer.session(Session(session_id, str(persona), expires_at))
        self.limits.count(now, {
            "conversations": 1,
            counter_name("persona", str(persona)): 1,
            counter_name("scenario", scenario or "free"): 1,
            counter_name("ref", _ref(data.get("ref"))): 1,
        })  # fmt: skip
        return _json(200, {
            "live": True,
            "token": token,
            "history": "",
            "orders": _orders(self.gateway, session_id, str(persona)),
        })  # fmt: skip

    def message(self, event: dict) -> dict:
        data = _body(event)
        if data is None:
            return _json(400, {"error": "bad-request"})
        now = self._now()
        try:
            session = self.signer.open_session(data.get("token"), int(now.timestamp()))
            history = self.signer.open_history(session.session_id, data.get("history"))
        except (BadSignature, ValueError, KeyError):
            return _json(400, {"error": "bad-session"})
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            return _json(400, {"error": "empty"})
        if len(text) > MAX_TEXT:
            return _json(400, {"error": "too-long", "max": MAX_TEXT})
        if session.turns >= MAX_TURNS:
            return _json(429, {"error": "conversation-full", "max_turns": MAX_TURNS})
        lang = _lang(data.get("lang"))

        if not self.live(now):
            return _json(429, {"error": "cap"})
        taken = self.limits.take_message(self._ip_key(event, now), now)
        if not taken.ok:
            return _json(429, {"error": "visitor"})

        assert self.model is not None
        ctx = SessionContext(session.session_id, session.persona, session.expires_at)
        toolbox = Toolbox(SupportService(self.gateway, ctx, self.clock))
        system = self.prompt + REPLY_LANGUAGE[lang]
        turn = run_turn(self.model, toolbox, system, history, text.strip(),
                        self.budgets, lang)  # fmt: skip
        usd = cost_usd(self.model.name, turn.usage.input_tokens, turn.usage.output_tokens)
        self.limits.add_spend(usd, now)

        decisions = [e.decision for e in turn.events if e.decision]
        counters = {
            "messages": 1,
            "visitors": 1 if taken.first_today else 0,
            "live": 1,
            "cost_micro": round(usd * 1_000_000),
            counter_name("stop", turn.stop.value): 1,
        }
        for d in decisions:
            counters[counter_name("decision", d)] = counters.get(counter_name("decision", d), 0) + 1
        self.limits.count(now, counters)
        print(json.dumps({
            "event": "turn", "persona": session.persona, "stop": turn.stop.value,
            "tools": [e.name for e in turn.events], "decisions": decisions,
            "model_calls": turn.model_calls, "input_tokens": turn.usage.input_tokens,
            "output_tokens": turn.usage.output_tokens, "usd": round(usd, 6),
            "seconds": round(turn.seconds, 2),
        }))  # fmt: skip

        next_session = Session(session.session_id, session.persona, session.expires_at,
                               session.turns + 1)  # fmt: skip
        return _json(200, {
            "reply": turn.reply,
            "stop": turn.stop.value,
            "handoff": turn.stop is not Stop.ANSWERED,
            "events": [asdict(e) for e in turn.events],
            "orders": _orders(self.gateway, session.session_id, session.persona),
            "token": self.signer.session(next_session),
            "history": self.signer.history(session.session_id, turn.messages),
            "left": taken.left,
            "turns_left": MAX_TURNS - next_session.turns,
            "usd": round(usd, 6),
            "seconds": round(turn.seconds, 1),
        })  # fmt: skip

    def recorded(self, event: dict) -> dict:
        data = _body(event) or {}
        scenario = data.get("scenario")
        if scenario in BY_ID:
            self.limits.count(self._now(), {
                "recorded": 1, counter_name("recorded", str(scenario)): 1,
                counter_name("ref", _ref(data.get("ref"))): 1,
            })  # fmt: skip
        return _json(200, {"ok": True})

    def handle(self, event: dict) -> dict:
        http = event.get("requestContext", {}).get("http", {})
        method, path = http.get("method", "GET"), event.get("rawPath", "/")
        try:
            if method == "POST" and path == "/api/message":
                return self.message(event)
            if method == "POST" and path == "/api/start":
                return self.start(event)
            if method == "POST" and path == "/api/recorded":
                return self.recorded(event)
            if method == "GET" and path == "/api/status":
                return self.status(event)
            if method == "GET" and path == "/api/catalog":
                return _json(200, catalog())
            if method in ("GET", "HEAD") and path in STATIC:
                name, content_type = STATIC[path]
                text = self.page() if name == "index.html" else (WEB_DIR / name).read_text("utf-8")
                return _reply(200, text, content_type, cache="public, max-age=300")
            return _json(404, {"error": "not-found"})
        except Exception as error:  # never leak a stack trace or the input
            print(json.dumps({"event": "error", "type": type(error).__name__, "path": path}))
            return _json(503 if path.startswith("/api/") else 500, {"error": "unavailable"})


# --- the deployed app ----------------------------------------------------------------


def _signing_key() -> bytes:
    local = os.environ.get("OPS_AGENT_SIGNING_KEY", "")
    if local:
        return local.encode()
    import boto3

    name = os.environ["OPS_AGENT_SIGNING_KEY_PARAMETER"]
    ssm = boto3.client("ssm")
    return ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"].encode()


@lru_cache(maxsize=1)
def app() -> App:
    import boto3

    from ops_agent.agent.bedrock import BedrockModel, client

    table = os.environ["OPS_AGENT_TABLE"]
    db = boto3.client("dynamodb")
    model_name = os.environ.get("OPS_AGENT_MODEL", "gpt-oss-120b")
    runtime = client(read_timeout=MODEL_READ_TIMEOUT, max_attempts=MODEL_ATTEMPTS)
    model = BedrockModel.named(model_name, runtime) if model_name else None
    prompt_path = Path(os.environ.get("OPS_AGENT_PROMPT", PROJECT_DIR / "prompts/system-v2.md"))
    limits = Limits(
        db,
        table,
        messages_per_ip=int(os.environ.get("OPS_AGENT_MESSAGES_PER_IP", "10")),
        daily_cap_usd=float(os.environ.get("OPS_AGENT_DAILY_CAP_USD", "0.10")),
    )
    return App(DynamoDBGateway(db, table), limits, Signer(_signing_key()), model,
               prompt_path.read_text("utf-8"),
               contact=os.environ.get("OPS_AGENT_CONTACT", ""))  # fmt: skip


def handler(event: dict, context: object = None) -> dict:
    started = time.perf_counter()
    reply = app().handle(event)
    if event.get("rawPath", "").startswith("/api/"):
        ms = round((time.perf_counter() - started) * 1000)
        print(json.dumps({"event": "request", "path": event.get("rawPath"),
                          "status": reply["statusCode"], "ms": ms}))  # fmt: skip
    return reply
