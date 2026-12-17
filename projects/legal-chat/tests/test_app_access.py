"""The access flow's routes (ADR-0022) with the real corpus, a moto table and a fake
mailer: sign-up, the code, the cookie, the quota on the answer, "Apagar meus dados"."""

import json

import boto3
import pytest
from moto import mock_aws

from legal_chat import app
from legal_chat.access import AccessStore
from legal_chat.answer import Generation

pytestmark = pytest.mark.skipif(
    not (app.DATA_DIR / "chunks.jsonl").exists(), reason="run `make ingest` first"
)

TABLE = "portfolio-legal-chat-access"
HOST = "abc123.lambda-url.us-east-2.on.aws"
QUESTION = "Comprei pela internet e me arrependi, posso devolver?"


class Mailer:
    def __init__(self):
        self.sent = []

    def send(self, to, code, link, lang):
        self.sent.append({"to": to, "code": code, "link": link, "lang": lang})


@pytest.fixture
def flow(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        client = boto3.client("dynamodb")
        client.create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        store, mailer = AccessStore(TABLE, lambda: b"k", client), Mailer()
        calls = []

        def generate(system, user):
            calls.append(user)
            return Generation("O CDC prevê 7 dias para desistir [cdc:art-49].", "end_turn")

        service = app.Service(app.DATA_DIR, generate=generate)
        service.allow_model = lambda: None  # the daily cap allows it
        monkeypatch.setattr(app, "ACCESS_TABLE", TABLE)
        monkeypatch.setattr(app, "access_store", lambda: store)
        monkeypatch.setattr(app, "mailer", lambda: mailer)
        monkeypatch.setattr(app, "service", lambda: service)
        yield mailer, calls, client


def call(method, path, body=None, cookie=None, content_type="application/json"):
    event = {
        "rawPath": path,
        "requestContext": {
            "http": {"method": method, "sourceIp": "203.0.113.7"},
            "domainName": HOST,
        },  # fmt: skip
        "headers": {"content-type": content_type} if content_type else {},
        "body": json.dumps(body) if body is not None else None,
    }
    if cookie:
        event["cookies"] = ["other=1", f"__Host-session={cookie}"]
    reply = app.handler(event)
    return reply["statusCode"], json.loads(reply["body"]), reply.get("cookies", [])


def sign_in(mailer, address="Ana@Example.com") -> str:
    status, data, _ = call("POST", "/api/access/start",
                           {"email": address, "transfer": True, "lang": "pt"})  # fmt: skip
    assert status == 200, data
    status, data, cookies = call(
        "POST", "/api/access/code", {"pending": data["pending"], "code": mailer.sent[-1]["code"]}
    )
    assert status == 200 and data["signed_in"], data
    return cookies[0].split(";")[0].split("=", 1)[1]


def test_the_flow_off_has_no_routes_and_the_page_says_so(monkeypatch):
    monkeypatch.setattr(app, "ACCESS_TABLE", "")
    app.access_store.cache_clear()
    status, data, _ = call("GET", "/api/access/me")
    assert (status, data) == (404, {"error": "not-found"})
    app._page.cache_clear()
    assert 'data-access="off"' in call_page()
    monkeypatch.setattr(app, "ACCESS_TABLE", TABLE)
    app._page.cache_clear()
    assert 'data-access="on"' in call_page()
    app._page.cache_clear()


def call_page() -> str:
    return app.handler({"rawPath": "/", "requestContext": {"http": {"method": "GET"}}})["body"]


def test_sign_up_needs_an_address_and_the_transfer_checkbox(flow):
    mailer, _, _ = flow
    assert call("POST", "/api/access/start", {"email": "ana", "transfer": True})[:2] == (
        400, {"error": "bad-email"})  # fmt: skip
    assert call("POST", "/api/access/start", {"email": "ana@example.com"})[:2] == (
        400, {"error": "no-consent"})  # fmt: skip
    assert call("POST", "/api/access/start", {"email": "ana@example.com", "transfer": "yes"})[
        :2] == (400, {"error": "no-consent"})  # fmt: skip
    # A cross-site form can post text/plain without a preflight: refused.
    assert call("POST", "/api/access/start", {"email": "ana@example.com", "transfer": True},
                content_type="text/plain")[0] == 415  # fmt: skip
    assert mailer.sent == []


def test_the_email_goes_to_the_address_with_a_link_to_this_host(flow):
    mailer, _, _ = flow
    status, data, _ = call(
        "POST", "/api/access/start", {"email": " Ana@Example.com ", "transfer": True, "lang": "en"}
    )
    assert status == 200 and set(data) == {"pending"}
    sent = mailer.sent[0]
    assert sent["to"] == "ana@example.com" and sent["lang"] == "en"
    assert sent["link"].startswith(f"https://{HOST}/#entrar=") and sent["link"].endswith("&lang=en")
    assert sent["code"] not in json.dumps(data)  # the code goes only in the email
    status, data, _ = call(
        "POST", "/api/access/start", {"email": "ana@example.com", "transfer": True}
    )
    assert (status, data) == (429, {"error": "too-soon"})


def test_the_code_sets_a_strict_cookie_and_the_answer_takes_one_of_ten(flow):
    mailer, calls, _ = flow
    status, data, _ = call("POST", "/api/ask", {"question": QUESTION})
    assert (data["kind"], data["reason"]) == ("sources_only", "no-session") and calls == []

    started = call("POST", "/api/access/start", {"email": "ana@example.com", "transfer": True})[1]
    status, data, _ = call("POST", "/api/access/code", {"pending": started["pending"], "code": "x"})
    assert (status, data) == (401, {"error": "wrong-code"})
    status, data, cookies = call(
        "POST", "/api/access/code", {"pending": started["pending"], "code": mailer.sent[0]["code"]}
    )
    assert status == 200 and data["questions_left"] == 10 and data["email"] == "ana@example.com"
    (cookie,) = cookies
    for part in ("__Host-session=", "Path=/", "Secure", "HttpOnly", "SameSite=Strict",
                 "Max-Age=86400"):  # fmt: skip
        assert part in cookie
    token = cookie.split(";")[0].split("=", 1)[1]

    data = call("POST", "/api/ask", {"question": QUESTION}, cookie=token)[1]
    assert data["kind"] == "generated" and len(calls) == 1
    assert call("GET", "/api/access/me", cookie=token)[1]["questions_left"] == 9
    data = call("POST", "/api/ask", {"question": "xyzzy plugh"}, cookie=token)[1]
    assert data["kind"] == "refused"  # the gate said no: no question taken
    assert call("GET", "/api/access/me", cookie=token)[1]["questions_left"] == 9


def test_the_stream_route_uses_the_same_quota(flow):
    mailer, calls, _ = flow
    token = sign_in(mailer)
    event = {"rawPath": app.STREAM_PATH, "requestContext": {"http": {"method": "POST"}},
             "cookies": [f"__Host-session={token}"],
             "body": json.dumps({"question": QUESTION})}  # fmt: skip
    status, headers, parts = app.stream_handler(event)
    lines = [json.loads(line) for line in b"".join(parts).decode().splitlines()]
    assert lines[-1]["type"] == "end" and lines[-1]["kind"] == "generated"
    assert call("GET", "/api/access/me", cookie=token)[1]["questions_left"] == 9

    event.pop("cookies")
    status, headers, parts = app.stream_handler(event)
    end = json.loads(b"".join(parts).decode().splitlines()[-1])
    assert end["reason"] == "no-session" and len(calls) == 1


def test_the_link_signs_in_through_the_stream_handler_with_its_cookie(flow):
    mailer, _, _ = flow
    call("POST", "/api/access/start", {"email": "ana@example.com", "transfer": True})
    token = mailer.sent[0]["link"].split("#entrar=")[1]
    event = {"rawPath": "/api/access/link", "requestContext": {"http": {"method": "POST"}},
             "headers": {"content-type": "application/json"},
             "body": json.dumps({"token": token})}  # fmt: skip
    status, headers, parts = app.stream_handler(event)
    assert status == 200 and headers["set-cookie"][0].startswith("__Host-session=")
    status, headers, parts = app.stream_handler(event)
    assert status == 401  # once


def test_delete_my_data_and_sign_out(flow):
    mailer, _, client = flow
    token = sign_in(mailer)
    status, data, cookies = call("POST", "/api/access/signout", {}, cookie=token)
    assert status == 200 and "Max-Age=0" in cookies[0]
    assert call("GET", "/api/access/me", cookie=token)[1]["signed_in"] is False

    token = sign_in(mailer, "bia@example.com")
    assert call("POST", "/api/access/delete", {})[:2] == (401, {"error": "no-session"})
    status, data, cookies = call("POST", "/api/access/delete", {}, cookie=token)
    assert status == 200 and data["signed_in"] is False and "Max-Age=0" in cookies[0]
    left = {item["pk"]["S"] for item in client.scan(TableName=TABLE)["Items"]}
    assert not [pk for pk in left if pk.startswith("email#bia")]
    assert "email#ana@example.com" in left  # someone else's stays


def test_a_failure_says_unavailable_without_the_address(flow, monkeypatch, capsys):
    mailer, _, _ = flow

    def broken(*args):
        raise ConnectionError("smtp down for ana@example.com")

    monkeypatch.setattr(mailer, "send", broken)
    status, data, _ = call(
        "POST", "/api/access/start", {"email": "ana@example.com", "transfer": True}
    )
    assert (status, data) == (503, {"error": "unavailable"})
    assert "ana@" not in capsys.readouterr().out
