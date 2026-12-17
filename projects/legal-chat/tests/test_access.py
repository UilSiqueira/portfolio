"""The access flow's store (ADR-0022), against DynamoDB simulated by moto (no AWS access)."""

from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from legal_chat import access
from legal_chat.access import AccessStore, Refused, mailbox, normalize, per_question

TABLE = "portfolio-legal-chat-access"
IP = "203.0.113.7"


class Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **delta) -> None:
        self.at += timedelta(**delta)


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


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(client, clock):
    return AccessStore(TABLE, lambda: b"test-key", client, now=clock)


def items(client) -> dict[str, dict]:
    return {item["pk"]["S"]: item for item in client.scan(TableName=TABLE)["Items"]}


def signed_in(store, address="ana@example.com", ip=IP) -> tuple[str, str]:
    started = store.start(address, ip)
    return mailbox(address), store.verify_code(started.pending, started.code)


def test_addresses_are_checked_and_one_mailbox_has_one_quota():
    assert normalize("  Ana.Silva@Example.COM ") == "ana.silva@example.com"
    for bad in ("", "ana", "ana@", "@example.com", "ana@example", "a b@example.com",
                "ana@exa_mple.com", "x" * 250 + "@example.com"):  # fmt: skip
        assert normalize(bad) is None, bad
    assert mailbox("ana.silva+cv@gmail.com") == "anasilva@gmail.com"
    assert mailbox("anasilva@googlemail.com") == "anasilva@gmail.com"
    assert mailbox("ana.silva+cv@example.com") == "ana.silva@example.com"


def test_the_code_opens_a_session_once_and_the_table_keeps_no_secret(store, client):
    started = store.start("ana@example.com", IP)
    assert len(started.code) == 6 and started.code.isdigit()
    stored = items(client)
    record = stored["email#ana@example.com"]
    assert record["email"]["S"] == "ana@example.com"
    assert record["notice"]["S"] == access.NOTICE
    assert record["questions_used"]["N"] == "0"
    assert "verified_at" not in record
    dump = repr(stored)
    for secret in (started.code, started.pending, started.token, IP):
        assert secret not in dump  # only hashes of the code, the link, the IP
    token = store.verify_code(started.pending, started.code)
    assert store.session(token) == "ana@example.com"
    assert "verified_at" in items(client)["email#ana@example.com"]
    assert token not in repr(items(client))
    with pytest.raises(Refused, match="expired"):  # single use
        store.verify_code(started.pending, started.code)


def test_the_link_opens_a_session_once(store):
    started = store.start("ana@example.com", IP)
    with pytest.raises(Refused, match="expired"):
        store.verify_link(started.pending + ".wrong")
    token = store.verify_link(started.token)
    assert store.session(token) == "ana@example.com"
    with pytest.raises(Refused, match="expired"):
        store.verify_link(started.token)
    with pytest.raises(Refused, match="expired"):  # the code of the same sign-in is spent too
        store.verify_code(started.pending, started.code)


def test_five_wrong_codes_drop_the_sign_in(store):
    started = store.start("ana@example.com", IP)
    wrong = f"{(int(started.code) + 1) % 1_000_000:06d}"
    for _ in range(access.MAX_TRIES - 1):
        with pytest.raises(Refused, match="wrong-code"):
            store.verify_code(started.pending, wrong)
    with pytest.raises(Refused, match="too-many-tries"):
        store.verify_code(started.pending, wrong)
    with pytest.raises(Refused, match="expired"):
        store.verify_code(started.pending, started.code)


def test_codes_and_sessions_expire(store, clock):
    started = store.start("ana@example.com", IP)
    clock.advance(minutes=16)
    with pytest.raises(Refused, match="expired"):
        store.verify_code(started.pending, started.code)
    key, token = signed_in(store, "bia@example.com")
    clock.advance(hours=24, seconds=1)
    assert store.session(token) is None


def test_ten_questions_per_address_then_none(store):
    key, _ = signed_in(store)
    assert [store.take_question(key) for _ in range(12)] == [None] * 10 + ["email-quota"] * 2
    assert store.usage(key).questions_left == 0
    assert store.take_question("nobody@example.com") == "email-quota"


def test_after_24_hours_a_new_code_gives_ten_more_and_the_history_stays(store, client, clock):
    key, token = signed_in(store)
    for _ in range(10):
        store.take_question(key)
    assert store.take_question(key) == "email-quota"
    clock.advance(hours=24, seconds=1)
    assert store.session(token) is None  # the session ends with the window
    assert store.take_question(key) == "email-quota"  # no questions without a new sign-in
    assert store.usage(key).questions_left == 0
    key, token = signed_in(store)
    usage = store.usage(key)
    assert usage.questions_left == 10
    assert usage.window_ends_at == int((clock.at + access.WINDOW).timestamp())
    store.take_question(key)
    record = items(client)["email#ana@example.com"]
    assert record["sign_ins"]["N"] == "2" and record["questions_total"]["N"] == "11"
    assert record["days"]["M"] == {"2026-12-16": {"N": "10"}, "2026-12-17": {"N": "1"}}
    assert record["signed_up_at"]["N"] < record["last_sign_in_at"]["N"]


def test_a_sign_in_within_the_window_keeps_its_questions(store, clock):
    key, first = signed_in(store)
    for _ in range(4):
        store.take_question(key)
    clock.advance(hours=20)
    key, second = signed_in(store)  # another device, same window
    assert store.usage(key).questions_left == 6
    clock.advance(hours=4, seconds=1)
    assert store.session(second) is None  # it ends with the window, not 24 h later


def test_the_record_goes_7_days_after_the_last_use(store, clock):
    key, token = signed_in(store)
    clock.advance(days=6)
    assert store.usage(key) is not None
    key, token = signed_in(store)  # used again: kept 7 more days
    store.take_question(key)
    clock.advance(days=6, hours=23)
    assert store.usage(key) is not None
    clock.advance(hours=1, seconds=1)
    assert store.usage(key) is None  # expired, even before TTL removes it
    assert store.session(token) is None


def test_resend_caps(store, clock):
    store.start("ana@example.com", IP)
    with pytest.raises(Refused, match="too-soon"):
        store.start("ana@example.com", "198.51.100.1")
    for n in range(1, access.SENDS_PER_ADDRESS):
        clock.advance(minutes=1, seconds=1)
        store.start("ana@example.com", f"198.51.100.{n}")
    clock.advance(minutes=1, seconds=1)
    with pytest.raises(Refused, match="address-limit"):
        store.start("Ana+other@example.com", "198.51.100.99")  # the same mailbox
    clock.advance(days=1)
    store.start("ana@example.com", IP)  # a new day


def test_sign_ups_per_ip_and_per_day(store, monkeypatch):
    for n in range(access.SIGNUPS_PER_IP):
        store.start(f"p{n}@example.com", IP)
    with pytest.raises(Refused, match="ip-limit"):
        store.start("other@example.com", IP)
    monkeypatch.setattr(access, "EMAILS_PER_DAY", access.SIGNUPS_PER_IP + 2)
    store.start("q1@example.com", "198.51.100.1")
    store.start("q2@example.com", "198.51.100.2")
    with pytest.raises(Refused, match="daily-limit"):
        store.start("q3@example.com", "198.51.100.3")


def test_delete_my_data_removes_the_record_and_ends_every_session(store, client):
    key, token = signed_in(store)
    other_token = store.verify_link(store.start("other@example.com", "198.51.100.1").token)
    store.delete(key, token)
    assert store.session(token) is None
    assert store.usage(key) is None
    assert not [pk for pk in items(client) if pk.startswith("email#ana")]
    assert store.session(other_token) == "other@example.com"  # someone else's stays


def test_deleting_does_not_give_new_questions(store, client, clock):
    key, token = signed_in(store)
    for _ in range(7):
        store.take_question(key)
    window_ends = store.usage(key).window_ends_at
    store.delete(key, token)
    markers = {pk: item for pk, item in items(client).items() if pk.startswith("used#")}
    assert len(markers) == 1 and "ana" not in repr(markers)  # a keyed hash, no address
    clock.advance(minutes=2)
    key, token = signed_in(store, "Ana+again@example.com")  # the same mailbox
    usage = store.usage(key)
    assert (usage.questions_left, usage.window_ends_at) == (3, window_ends)
    store.take_question(key)
    store.delete(key, token)  # deleting again keeps the newer count
    clock.advance(minutes=2)
    key, _ = signed_in(store)
    assert store.usage(key).questions_left == 2
    clock.advance(hours=24)  # the window is over: 10 new questions, as without deleting
    key, _ = signed_in(store, "ana@example.com", "198.51.100.9")
    assert store.usage(key).questions_left == 10


def test_a_pending_sign_in_cannot_reopen_a_deleted_record(store, clock):
    key, token = signed_in(store)
    clock.advance(minutes=2)
    started = store.start("ana@example.com", IP)
    store.delete(key, token)
    with pytest.raises(Refused, match="expired"):
        store.verify_code(started.pending, started.code)


def test_sign_out_ends_only_that_session(store):
    key, first = signed_in(store)
    second = store.verify_link(store.start("other@example.com", "198.51.100.1").token)
    store.sign_out(first)
    assert store.session(first) is None
    assert store.session(second) == "other@example.com"


def test_a_question_is_taken_once_and_given_back_when_the_cap_refuses(store):
    key, _ = signed_in(store)
    calls = []

    def cap():
        calls.append("cap")
        return None

    allow = per_question(lambda: store.take_question(key), lambda: store.give_back(key), cap)
    assert [allow(), allow(), allow()] == [None, None, None]  # the answer, then two checks
    assert store.usage(key).questions_left == 9 and len(calls) == 3

    full = per_question(lambda: store.take_question(key), lambda: store.give_back(key),
                        lambda: "daily-cap")  # fmt: skip
    assert full() == "daily-cap"
    assert store.usage(key).questions_left == 9  # given back

    for _ in range(9):
        store.take_question(key)
    calls.clear()
    empty = per_question(lambda: store.take_question(key), lambda: store.give_back(key), cap)
    assert empty() == "email-quota"
    assert calls == []  # an address without questions never touches the global cap


def test_dynamodb_down_fails_closed(clock):
    class Down:
        def __getattr__(self, name):
            def fail(**kwargs):
                raise ConnectionError("unreachable")

            return fail

    store = AccessStore(TABLE, lambda: b"k", Down(), now=clock)
    assert store.take_question("ana@example.com") == "access-unavailable"
    with pytest.raises(ConnectionError):
        store.start("ana@example.com", IP)
    with pytest.raises(ConnectionError):
        store.session("token")
