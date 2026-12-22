"""The author's panel (admin.py), against DynamoDB simulated by moto, a fake mailer and a
fake CloudWatch: only the author's address gets a code, the page cannot tell, the data
route needs the session."""

import json
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from legal_chat import admin
from legal_chat.access import AccessStore

TABLE = "portfolio-legal-chat-access"
AUTHOR = "author@example.com"


class Mailer:
    def __init__(self):
        self.sent = []

    def deliver(self, mail):
        self.sent.append(mail)


class CloudWatch:
    def __init__(self, fail=False):
        self.fail = fail

    def list_metrics(self, **kwargs):
        if self.fail:
            raise ConnectionError("down")
        assert kwargs == {"Namespace": "AWS/CloudFront", "MetricName": "Requests"}
        return {"Metrics": [{"Namespace": "AWS/CloudFront", "MetricName": "Requests",
                             "Dimensions": [{"Name": "DistributionId", "Value": "E1"},
                                            {"Name": "Region", "Value": "Global"}]}]}  # fmt: skip

    def get_metric_data(self, MetricDataQueries, StartTime, EndTime):
        assert len(MetricDataQueries) == 1 and (EndTime - StartTime) == timedelta(days=14)
        day = EndTime - timedelta(days=1)
        return {"MetricDataResults": [{"Timestamps": [day, day - timedelta(days=2)],
                                       "Values": [42.0, 7.0]}]}  # fmt: skip


@pytest.fixture
def panel(monkeypatch):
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
        store, mailer = admin.AdminStore(TABLE, lambda: AUTHOR, client), Mailer()
        monkeypatch.setattr(admin, "store", lambda: store)
        monkeypatch.setattr(admin, "mailer", lambda: mailer)
        monkeypatch.setattr(admin, "cloudwatch", lambda: CloudWatch())
        monkeypatch.setattr(admin, "SENDER", "portfolio@example.com")
        yield client, mailer


def call(method, path, body=None, cookie=None):
    event = {"rawPath": path, "requestContext": {"http": {"method": method}},
             "headers": {"content-type": "application/json"},
             "body": json.dumps(body) if body is not None else None}  # fmt: skip
    if cookie:
        event["cookies"] = [f"__Host-admin={cookie}"]
    reply = admin.handler(event)
    data = (
        json.loads(reply["body"])
        if reply["headers"]["content-type"] == "application/json"
        else None
    )
    return reply["statusCode"], data, reply.get("cookies", [])


def code_of(mail) -> str:
    return mail.get_content().split(": ")[1][:6]


def sign_in(mailer) -> str:
    pending = call("POST", "/api/start", {"email": " Author@Example.com "})[1]["pending"]
    status, data, cookies = call(
        "POST", "/api/code", {"pending": pending, "code": code_of(mailer.sent[-1])}
    )
    assert status == 200 and data == {"signed_in": True}
    return cookies[0].split(";")[0].split("=", 1)[1]


def test_the_page_is_served_with_a_strict_policy(panel):
    reply = admin.handler({"rawPath": "/", "requestContext": {"http": {"method": "GET"}}})
    assert reply["statusCode"] == 200 and "Painel do portfólio" in reply["body"]
    assert "frame-ancestors 'none'" in reply["headers"]["content-security-policy"]
    assert reply["headers"]["x-robots-tag"] == "noindex"


def test_only_the_author_gets_a_code_and_the_reply_is_the_same(panel):
    client, mailer = panel
    other = call("POST", "/api/start", {"email": "someone@example.com"})
    mine = call("POST", "/api/start", {"email": AUTHOR})
    assert other[0] == mine[0] == 200 and set(other[1]) == set(mine[1]) == {"pending"}
    assert len(mailer.sent) == 1 and mailer.sent[0]["To"] == AUTHOR
    stored = repr(client.scan(TableName=TABLE)["Items"])
    assert code_of(mailer.sent[0]) not in stored and AUTHOR not in stored
    status, data, _ = call("POST", "/api/code", {"pending": other[1]["pending"], "code": "000000"})
    assert (status, data) == (401, {"error": "expired"})  # no code exists for another address


def test_the_data_needs_the_session(panel):
    client, mailer = panel
    assert call("GET", "/api/data")[:2] == (401, {"error": "no-session"})
    token = sign_in(mailer)
    status, data, _ = call("GET", "/api/data", cookie=token)
    assert status == 200 and data["visitors"] == []
    assert len(data["visits"]) == 14 and data["visits"][-1]["requests"] == 42
    assert data["visits"][-3]["requests"] == 7 and data["visits"][0]["requests"] == 0
    status, _, cookies = call("POST", "/api/signout", {}, cookie=token)
    assert status == 200 and "Max-Age=0" in cookies[0]
    assert call("GET", "/api/data", cookie=token)[0] == 401


def test_the_session_cookie_is_strict(panel):
    _, mailer = panel
    pending = call("POST", "/api/start", {"email": AUTHOR})[1]["pending"]
    _, _, cookies = call("POST", "/api/code", {"pending": pending, "code": code_of(mailer.sent[0])})
    for part in ("__Host-admin=", "Path=/", "Secure", "HttpOnly", "SameSite=Strict",
                 "Max-Age=43200"):  # fmt: skip
        assert part in cookies[0]


def test_visitors_show_the_chat_s_history(panel):
    client, mailer = panel
    chat = AccessStore(TABLE, lambda: b"k", client)
    started = chat.start("ana@example.com", "203.0.113.7")
    key = "ana@example.com"
    chat.verify_code(started.pending, started.code)
    chat.take_question(key)
    chat.take_question(key)
    token = sign_in(mailer)
    (row,) = call("GET", "/api/data", cookie=token)[1]["visitors"]
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    assert row["email"] == "ana@example.com" and row["sign_ins"] == 1
    assert row["questions"] == 2 and row["per_day"] == {today: 2}
    assert row["deleted_on"] > row["last_question_at"]


def test_wrong_codes_and_the_daily_limit(panel, monkeypatch):
    _, mailer = panel
    pending = call("POST", "/api/start", {"email": AUTHOR})[1]["pending"]
    for _ in range(admin.MAX_TRIES - 1):
        assert call("POST", "/api/code", {"pending": pending, "code": "x"})[1] == {
            "error": "wrong-code"}  # fmt: skip
    assert call("POST", "/api/code", {"pending": pending, "code": "x"})[1] == {
        "error": "too-many-tries"}  # fmt: skip
    monkeypatch.setattr(admin, "ADMIN_EMAILS_PER_DAY", 2)
    call("POST", "/api/start", {"email": AUTHOR})
    status, data, _ = call("POST", "/api/start", {"email": AUTHOR})
    assert status == 200 and "pending" in data  # the same reply, and no email
    assert len(mailer.sent) == 2


def test_cloudwatch_down_still_shows_the_visitors(panel, monkeypatch, capsys):
    _, mailer = panel
    token = sign_in(mailer)
    monkeypatch.setattr(admin, "cloudwatch", lambda: CloudWatch(fail=True))
    status, data, _ = call("GET", "/api/data", cookie=token)
    assert status == 200 and data["visits"] is None and data["visitors"] == []
    assert "visits_error" in capsys.readouterr().out


def test_nothing_personal_in_the_logs(panel, capsys):
    _, mailer = panel
    sign_in(mailer)
    call("POST", "/api/start", {"email": "someone@example.com"})
    out = capsys.readouterr().out
    assert "@" not in out and code_of(mailer.sent[0]) not in out


def test_the_panel_shows_the_chat_and_the_agent_by_day(panel, monkeypatch):
    client, mailer = panel
    client.create_table(
        TableName="agent",
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"},
                   {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                              {"AttributeName": "SK", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )  # fmt: skip
    day = admin._now().strftime("%Y-%m-%d")
    client.put_item(TableName="agent", Item={"PK": {"S": f"STATS#{day}"}, "SK": {"S": "DAY"},
                    "conversations": {"N": "3"}, "messages": {"N": "7"},
                    "expires_at": {"N": "1"}})  # fmt: skip
    client.put_item(TableName="agent", Item={"PK": {"S": f"SPEND#{day}"}, "SK": {"S": "DAY"},
                    "micro_usd": {"N": "6500"}})  # fmt: skip
    client.put_item(TableName=TABLE, Item={"pk": {"S": f"stats#{day}"},
                    "questions": {"N": "5"}, "kind_generated": {"N": "4"}})  # fmt: skip
    monkeypatch.setattr(admin, "QUOTA_TABLE", TABLE)
    monkeypatch.setattr(admin, "AGENT_TABLE", "agent")
    monkeypatch.setattr(admin, "dynamodb", lambda: client)
    data = call("GET", "/api/data", cookie=sign_in(mailer))[1]
    assert data["chat"] == [{"day": day, "questions": 5, "kind_generated": 4}]
    assert data["agent"] == [{"day": day, "conversations": 3, "messages": 7, "spend_usd": 0.0065}]


def test_a_missing_table_leaves_only_its_block_empty(panel, monkeypatch, capsys):
    client, mailer = panel
    monkeypatch.setattr(admin, "AGENT_TABLE", "no-such-table")
    monkeypatch.setattr(admin, "dynamodb", lambda: client)
    status, data, _ = call("GET", "/api/data", cookie=sign_in(mailer))
    assert status == 200 and data["agent"] is None and data["chat"] == []
    assert "agent_error" in capsys.readouterr().out
