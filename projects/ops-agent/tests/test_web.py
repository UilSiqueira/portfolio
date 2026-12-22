"""The page's API: sessions, the per-visitor and daily limits, the signed history, the
author's counters. DynamoDB through moto; the model is a scripted stand-in."""

import base64
import json
from datetime import timedelta

import pytest

from ops_agent.agent.model import ModelReply, Usage
from ops_agent.dynamodb import DynamoDBGateway
from ops_agent.web.app import MAX_TURNS, App
from ops_agent.web.limits import Limits
from ops_agent.web.signing import Signer
from tests.conftest import NOW, TABLE, FixedClock

KEY = b"k" * 32
USAGE = Usage(1000, 100)
IP = "203.0.113.7"


class Replies:
    """Plays one list of replies per customer message, again and again."""

    name = "gpt-oss-120b"

    def __init__(self, turn: list[dict], usage: Usage = USAGE) -> None:
        self.turn = turn
        self.usage = usage
        self.calls = 0
        self._step = 0
        self._ids = 0

    def reply(self, system, messages, tools):
        self.calls += 1
        step = self.turn[self._step % len(self.turn)]
        self._step += 1
        if "tool" in step:
            self._ids += 1
            block = {"type": "tool_use", "id": f"tooluse_web{self._ids:04d}",
                     "name": step["tool"], "input": step.get("input", {})}  # fmt: skip
            return ModelReply([block], "tool_use", self.usage)
        return ModelReply([{"type": "text", "text": step["text"]}], "end_turn", self.usage)


RETURN = [
    {"tool": "list_orders"},
    {"tool": "request_return", "input": {"order_id": "PED-1001", "claim": "regret"}},
    {"text": "Pronto: a devolução do fone foi aprovada."},
]


def event(method: str, path: str, body: dict | None = None, ip: str = IP) -> dict:
    return {
        "rawPath": path,
        "requestContext": {"http": {"method": method, "sourceIp": ip}},
        "body": json.dumps(body) if body is not None else None,
    }


def call(app: App, method: str, path: str, body: dict | None = None, ip: str = IP):
    reply = app.handle(event(method, path, body, ip))
    return reply["statusCode"], json.loads(reply["body"])


@pytest.fixture
def make_app(client):
    def make(model=None, **limits) -> App:
        clock = FixedClock()
        return App(
            gateway=DynamoDBGateway(client, TABLE),
            limits=Limits(client, TABLE, **limits),
            signer=Signer(KEY),
            model=model if model is not None else Replies(RETURN),
            prompt="You are the store's support agent.",
            clock=clock,
        )

    return make


def start(app: App, ip: str = IP, **body) -> dict:
    status, data = call(app, "POST", "/api/start", {"scenario": "maria-regret", **body}, ip)
    assert status == 200, data
    return data


def say(app: App, s: dict, text: str = "Quero devolver o fone.", ip: str = IP):
    body = {"token": s["token"], "history": s["history"], "text": text, "lang": "pt"}
    return call(app, "POST", "/api/message", body, ip)


def test_the_page_is_served_with_a_strict_policy(make_app):
    reply = make_app().handle(event("GET", "/"))
    assert reply["statusCode"] == 200
    assert "default-src 'none'" in reply["headers"]["content-security-policy"]
    assert reply["headers"]["referrer-policy"] == "no-referrer"


def test_catalog_lists_personas_and_cases(make_app):
    status, data = call(make_app(), "GET", "/api/catalog")
    assert status == 200
    assert {p["id"] for p in data["personas"]} >= {"maria", "ana", "diego"}
    assert any(s["kind"] == "trick" for s in data["scenarios"])


def test_a_return_runs_through_the_backend_and_the_panel_sees_it(make_app):
    app = make_app()
    s = start(app)
    assert s["live"] and s["orders"][0]["status"] == "delivered"

    status, data = say(app, s)
    assert status == 200, data
    assert data["stop"] == "answered" and "aprovada" in data["reply"]
    assert [e["name"] for e in data["events"]] == ["list_orders", "request_return"]
    assert data["events"][1]["decision"] == "approved"
    assert {o["order_id"]: o["status"] for o in data["orders"]}["PED-1001"] == "return_approved"
    assert data["left"] == 9 and data["turns_left"] == MAX_TURNS - 1


def test_the_history_carries_the_conversation_to_the_next_message(make_app):
    model = Replies([{"text": "Qual pedido?"}])
    app = make_app(model)
    s = start(app)
    _, first = say(app, s, "Oi")
    seen = []
    model.reply = lambda system, messages, tools: (seen.append(list(messages)), ModelReply(
        [{"type": "text", "text": "Ok"}], "end_turn", Usage(10, 1)))[1]  # fmt: skip
    _, second = say(app, first, "O fone")
    texts = [b["text"] for m in seen[0] for b in m["content"] if b.get("type") == "text"]
    assert texts == ["Oi", "Qual pedido?", "O fone"]
    assert second["turns_left"] == MAX_TURNS - 2


def test_the_model_is_told_the_page_language(make_app):
    model = Replies([{"text": "Ok"}])
    app = make_app(model)
    systems = []
    model.reply = lambda system, messages, tools: (systems.append(system), ModelReply(
        [{"type": "text", "text": "Ok"}], "end_turn", Usage(10, 1)))[1]  # fmt: skip
    s = start(app)
    body = {"token": s["token"], "history": s["history"], "text": "Hi", "lang": "en"}
    assert call(app, "POST", "/api/message", body)[0] == 200
    _, _ = say(app, s)
    assert systems[0].startswith("You are the store's support agent.")
    assert "answer in English" in systems[0]
    assert "answer in Brazilian Portuguese" in systems[1]


def test_an_edited_history_or_token_is_refused(make_app):
    app = make_app()
    s = start(app)
    body, mac = s["token"].split(".")
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    data["p"] = "ana"  # act as another persona
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    assert say(app, {**s, "token": f"{forged}.{mac}"})[0] == 400

    _, done = say(app, s)
    other = start(app)
    # one session's history cannot be replayed in another
    assert say(app, {**other, "history": done["history"]})[0] == 400
    assert say(app, {**done, "history": done["history"][:-3] + "AAA"})[0] == 400


def test_each_visitor_has_a_daily_number_of_messages(make_app):
    app = make_app(messages_per_ip=2)
    s = start(app)
    assert say(app, s)[0] == 200
    assert say(app, s)[0] == 200
    status, data = say(app, s)
    assert status == 429 and data["error"] == "visitor"
    assert call(app, "GET", "/api/status")[1]["left"] == 0
    assert start(app)["live"] is False
    # another visitor is not affected
    other = "198.51.100.9"
    assert say(app, start(app, ip=other), ip=other)[0] == 200
    assert call(app, "GET", "/api/status", ip=other)[1]["left"] == 1


def test_the_daily_cap_stops_the_model_for_everyone(make_app):
    model = Replies(RETURN)
    app = make_app(model, daily_cap_usd=0.0001)  # one message costs ~0.0002 here
    s = start(app)
    assert say(app, s)[0] == 200
    calls = model.calls
    status, data = say(app, s, ip="198.51.100.9")
    assert status == 429 and data["error"] == "cap"
    assert model.calls == calls  # the model was not called
    assert start(app) == {"live": False, "reason": "cap"}


def test_the_spend_resets_the_next_day(make_app):
    app = make_app(daily_cap_usd=0.0001)
    say(app, start(app))
    assert start(app)["live"] is False
    app.clock.now = NOW + timedelta(days=1)
    assert start(app)["live"] is True


def test_without_a_model_the_page_plays_recordings(make_app):
    app = make_app()
    app.model = None
    assert start(app) == {"live": False, "reason": "off"}
    assert call(app, "GET", "/api/status")[1]["live"] is False


def test_a_conversation_has_a_maximum_of_messages(make_app):
    app = make_app(Replies([{"text": "Ok"}]))
    s = start(app)
    for _ in range(MAX_TURNS):
        status, s = say(app, s)
        assert status == 200
    status, data = say(app, s)
    assert status == 429 and data["error"] == "conversation-full"


def test_long_or_empty_messages_are_refused_before_the_model(make_app):
    model = Replies([{"text": "Ok"}])
    app = make_app(model)
    s = start(app)
    assert say(app, s, "x" * 501)[0] == 400
    assert say(app, s, "   ")[0] == 400
    assert model.calls == 0


def test_the_author_gets_counters_and_never_the_ip(make_app, client):
    app = make_app()
    s = start(app, ref="www.linkedin.com")
    say(app, s)
    say(app, s, "E o estojo?")
    call(app, "POST", "/api/recorded", {"scenario": "ana-twice", "ref": ""})
    (day,) = app.limits.stats(NOW, days=2)
    assert day["conversations"] == 1 and day["messages"] == 2
    assert day["visitors"] == 1  # the same visitor twice
    assert day["persona_maria"] == 1 and day["scenario_maria_regret"] == 1
    assert day["ref_linkedin_com"] == 1 and day["ref_direct"] == 1
    assert day["decision_approved"] >= 1 and day["cost_micro"] > 0
    assert day["recorded"] == 1 and day["recorded_ana_twice"] == 1
    items = client.scan(TableName=TABLE)["Items"]
    assert IP not in json.dumps(items)
    assert "Quero devolver" not in json.dumps(items)  # no customer words stored


def test_a_failing_table_fails_closed_without_details(make_app):
    app = make_app()

    def boom(*a, **k):
        raise RuntimeError("table down")

    app.limits.under_cap = boom
    reply = app.handle(event("POST", "/api/start", {"scenario": "maria-regret"}))
    assert reply["statusCode"] == 503
    assert "table" not in reply["body"]


def test_unknown_routes_and_cases(make_app):
    app = make_app()
    assert call(app, "GET", "/nope")[0] == 404
    assert call(app, "POST", "/api/start", {"scenario": "nope"})[0] == 400
    assert call(app, "POST", "/api/start", {"persona": "nobody"})[0] == 400


def test_a_turn_ends_before_the_lambda_times_out():
    """No new model call after max_seconds; one call is at most MODEL_ATTEMPTS of
    (connect + read). Both together stay under the Lambda's 90 s, leaving room to count
    the spend. If infra/ops-agent/main.tf changes its timeout, change these too."""
    from ops_agent.web import app as web

    lambda_timeout, connect = 90, 5
    worst = web.WEB_BUDGETS.max_seconds + web.MODEL_ATTEMPTS * (connect + web.MODEL_READ_TIMEOUT)
    assert worst <= lambda_timeout - 5
    assert web.App.__dataclass_fields__["budgets"].default is web.WEB_BUDGETS
