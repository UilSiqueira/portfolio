"""The chat's daily counters for the panel (stats.py), against moto."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from legal_chat.quota import DailyCap, VisitorQuota
from legal_chat.stats import DailyStats, answer_counters, read_days

TABLE = "portfolio-legal-chat-quota"
DAY = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)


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


def test_an_answer_adds_its_kind_reason_and_language():
    assert answer_counters("sources_only", "stopped:max_tokens", "en") == {
        "questions": 1, "kind_sources_only": 1, "lang_en": 1, "reason_stopped": 1,
    }  # fmt: skip
    assert answer_counters("generated", None, "pt") == {
        "questions": 1, "kind_generated": 1, "lang_pt": 1,
    }  # fmt: skip


def test_the_panel_reads_the_days_with_the_model_calls(client):
    stats = DailyStats(TABLE, client, now=lambda: DAY)
    stats.add(answer_counters("generated", None, "pt"))
    stats.add(answer_counters("sources_only", "visitor-limit", "pt"))
    DailyCap(TABLE, 100, client, now=lambda: DAY).take()
    earlier = DailyStats(TABLE, client, now=lambda: DAY - timedelta(days=2))
    earlier.add({"questions": 3})

    days = read_days(client, TABLE, DAY, days=7)
    assert [d["day"] for d in days] == ["2026-12-22", "2026-12-20"]
    assert days[0] == {"day": "2026-12-22", "questions": 2, "kind_generated": 1,
                       "kind_sources_only": 1, "reason_visitor_limit": 1, "lang_pt": 2,
                       "model_calls": 1}  # fmt: skip
    assert days[1] == {"day": "2026-12-20", "questions": 3}


def test_a_visitor_is_counted_once_a_day(client):
    stats = DailyStats(TABLE, client, now=lambda: DAY)
    quota = VisitorQuota(TABLE, 10, lambda: b"k" * 32, client, now=lambda: DAY,
                         on_new_visitor=lambda: stats.add({"visitors": 1}))  # fmt: skip
    for _ in range(3):
        quota.take("203.0.113.7")
    quota.take("198.51.100.1")
    assert read_days(client, TABLE, DAY, days=1)[0]["visitors"] == 2


def test_counters_never_break_an_answer():
    class Down:
        def update_item(self, **kwargs):
            raise ConnectionError("no network")

    DailyStats(TABLE, Down(), now=lambda: DAY).add({"questions": 1})  # no exception
