"""The daily ceiling on model calls, against DynamoDB simulated by moto (no AWS access)."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from legal_chat.quota import DailyCap, VisitorQuota

TABLE = "portfolio-legal-chat-quota"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        dynamodb = boto3.client("dynamodb")
        dynamodb.create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield dynamodb


class Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 12, 11, 23, 59, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at


class Counting:
    """Wraps the client to count the writes that reach DynamoDB."""

    def __init__(self, client) -> None:
        self.client, self.writes = client, 0

    def update_item(self, **kwargs):
        self.writes += 1
        return self.client.update_item(**kwargs)


def item(client, day: str) -> dict:
    return client.get_item(TableName=TABLE, Key={"pk": {"S": f"model-calls#{day}"}})["Item"]


def test_allows_up_to_the_limit_then_refuses(client):
    clock = Clock()
    cap = DailyCap(TABLE, 3, client, now=clock)
    assert [cap.take() for _ in range(5)] == [None, None, None, "daily-cap", "daily-cap"]
    stored = item(client, "2026-12-11")
    assert stored["calls"] == {"N": "3"}
    expires = datetime.fromtimestamp(int(stored["expires_at"]["N"]), UTC)
    assert expires == clock.at + timedelta(days=2)


def test_a_new_utc_day_starts_from_zero(client):
    clock = Clock()
    cap = DailyCap(TABLE, 1, client, now=clock)
    assert cap.take() is None and cap.take() == "daily-cap"
    clock.at += timedelta(minutes=2)  # 00:01 UTC on the 12th
    assert cap.take() is None
    assert item(client, "2026-12-12")["calls"] == {"N": "1"}


def test_instances_share_the_count(client):
    clock = Clock()
    first, second = DailyCap(TABLE, 2, client, now=clock), DailyCap(TABLE, 2, client, now=clock)
    assert first.take() is None and second.take() is None
    assert first.take() == "daily-cap" and second.take() == "daily-cap"


def test_the_limit_is_enforced_by_the_write_itself(client):
    """Concurrent instances stay within the limit because DynamoDB applies the condition
    and the increment atomically; moto does not simulate that across threads, so this
    checks the request carries the condition instead."""
    sent = {}

    class Spy:
        def update_item(self, **kwargs):
            sent.update(kwargs)

    DailyCap(TABLE, 7, Spy(), now=Clock()).take()
    assert sent["ConditionExpression"] == "attribute_not_exists(calls) OR calls < :limit"
    assert sent["ExpressionAttributeValues"][":limit"] == {"N": "7"}
    assert sent["UpdateExpression"].startswith("ADD calls :one")


def test_after_the_limit_an_instance_stops_writing(client):
    counting = Counting(client)
    cap = DailyCap(TABLE, 2, counting, now=Clock())
    for _ in range(100):
        cap.take()
    assert counting.writes == 3  # two allowed, one refused, then no more writes today


def test_zero_means_no_model_calls_and_no_writes(client):
    counting = Counting(client)
    assert DailyCap(TABLE, 0, counting, now=Clock()).take() == "daily-cap"
    assert counting.writes == 0
    with pytest.raises(ValueError):
        DailyCap(TABLE, -1, counting)


def test_fails_closed_when_dynamodb_is_unreachable(client):
    cap = DailyCap("no-such-table", 5, client, now=Clock())
    assert cap.take() == "cap-unavailable"
    assert cap.take() == "cap-unavailable"  # not remembered: the next call tries again


KEY = b"k" * 32


def visitors(client, clock, limit=3) -> VisitorQuota:
    return VisitorQuota(TABLE, limit, lambda: KEY, client=client, now=clock)


def test_each_visitor_gets_its_own_questions_a_day(client):
    clock = Clock()
    quota = visitors(client, clock)
    assert [quota.take("203.0.113.7") for _ in range(4)] == [None, None, None, "visitor-limit"]
    assert quota.take("198.51.100.1") is None  # another visitor
    clock.at += timedelta(minutes=2)  # the next UTC day
    assert quota.take("203.0.113.7") is None


def test_the_ip_is_never_stored(client):
    clock = Clock()
    visitors(client, clock).take("203.0.113.7")
    items = client.scan(TableName=TABLE)["Items"]
    assert len(items) == 1 and "203.0.113.7" not in str(items)
    assert items[0]["pk"]["S"].startswith("visitor#2026-12-11#")
    assert int(items[0]["expires_at"]["N"]) > clock().timestamp()


def test_a_question_given_back_can_be_asked_again(client):
    quota = visitors(client, Clock(), limit=1)
    assert quota.take("203.0.113.7") is None
    quota.give_back("203.0.113.7")
    assert quota.take("203.0.113.7") is None
    assert quota.take("203.0.113.7") == "visitor-limit"


def test_the_visitor_quota_fails_closed(client):
    class Down:
        def update_item(self, **kwargs):
            raise ConnectionError("no network")

    quota = VisitorQuota(TABLE, 10, lambda: KEY, client=Down(), now=Clock())
    assert quota.take("203.0.113.7") == "cap-unavailable"
    quota.give_back("203.0.113.7")  # never raises
    assert visitors(client, Clock(), limit=0).take("203.0.113.7") == "visitor-limit"
