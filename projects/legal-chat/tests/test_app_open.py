"""The open chat (ADR-0022, updated 2026-12-22): no sign-in, 10 questions from the model
per visitor and day, then the daily cap; with the real corpus and a moto table."""

import json

import boto3
import pytest
from moto import mock_aws

from legal_chat import app
from legal_chat.answer import Generation
from legal_chat.quota import VisitorQuota

pytestmark = pytest.mark.skipif(
    not (app.DATA_DIR / "chunks.jsonl").exists(), reason="run `make ingest` first"
)

TABLE = "portfolio-legal-chat-quota"
QUESTION = "Comprei pela internet e me arrependi, posso devolver?"


@pytest.fixture
def open_chat(monkeypatch):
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
        calls, cap = [], {"refuse": None}

        def generate(system, user):
            calls.append(user)
            return Generation("O CDC prevê 7 dias para desistir [cdc:art-49].", "end_turn")

        service = app.Service(app.DATA_DIR, generate=generate)
        service.allow_model = lambda: cap["refuse"]
        quota = VisitorQuota(TABLE, 10, lambda: b"k" * 32, client=client)
        monkeypatch.setattr(app, "ACCESS_TABLE", "")
        monkeypatch.setattr(app, "access_store", lambda: None)
        monkeypatch.setattr(app, "visitor_quota", lambda: quota)
        monkeypatch.setattr(app, "service", lambda: service)
        yield calls, cap, client


def ask(ip="203.0.113.7"):
    event = {
        "rawPath": "/api/ask",
        "requestContext": {"http": {"method": "POST", "sourceIp": ip}},
        "headers": {"content-type": "application/json"},
        "body": json.dumps({"question": QUESTION, "lang": "pt"}),
    }
    reply = app.handler(event)
    assert reply["statusCode"] == 200
    return json.loads(reply["body"])


def test_a_visitor_gets_ten_written_answers_a_day_then_sources(open_chat):
    calls, _, _ = open_chat
    answers = [ask() for _ in range(11)]
    assert [a["kind"] for a in answers[:10]] == ["generated"] * 10
    assert answers[10]["reason"] == "visitor-limit" and answers[10]["sources"]
    assert len(calls) == 10
    assert ask("198.51.100.1")["kind"] == "generated"  # another visitor


def test_a_question_the_daily_cap_refuses_is_given_back(open_chat):
    calls, cap, client = open_chat
    cap["refuse"] = "daily-cap"
    assert ask()["reason"] == "daily-cap"
    items = client.scan(TableName=TABLE)["Items"]
    assert [i["questions"]["N"] for i in items] == ["0"]
    assert "203.0.113.7" not in str(items)
    assert calls == []
