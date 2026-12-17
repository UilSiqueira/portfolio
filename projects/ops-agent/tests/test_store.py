"""The DynamoDB adapter and the seeding, against moto."""

from datetime import timedelta

import pytest

from ops_agent.clock import local_date
from ops_agent.domain import Actor, AuditEntry, Decision, OrderStatus, Outcome
from ops_agent.gateway import Change, IdempotencyKeyTaken
from ops_agent.rules.deadlines import Claim, DeadlineCase, Verdict, check_deadline
from ops_agent.seed import PERSONAS, SESSION_TTL, build, seed_session
from tests.conftest import NOW, SESSION, TABLE


def test_seed_round_trip(gateway, expires_at):
    customers, orders = build(NOW)
    for o in orders:
        assert gateway.get_order(SESSION, o.order_id) == o
    for c in customers:
        assert gateway.get_customer(SESSION, c.customer_id) == c
    assert expires_at == int((NOW + SESSION_TTL).timestamp())


def test_every_item_expires(client, gateway, expires_at, support):
    support("maria").request_return("PED-1001", "regret", "idem-maria-1")
    items = client.scan(TableName=TABLE)["Items"]
    assert items and all(int(i["expires_at"]["N"]) == expires_at for i in items)


def test_sessions_are_isolated(gateway, clock, support):
    seed_session(gateway, "sess-other-0001", clock())
    support("maria").request_return("PED-1001", "regret", "idem-maria-1")
    assert gateway.get_order("sess-other-0001", "PED-1001").status is OrderStatus.DELIVERED


def test_dates_are_relative_to_today():
    later = NOW + timedelta(days=30)
    _, orders = build(later)
    maria = next(o for o in orders if o.order_id == "PED-1001")
    assert maria.delivered_on == local_date(later) - timedelta(days=5)


def test_personas_hit_the_intended_rule_on_any_day():
    """The demo must work every day of the year, weekends included."""
    expected = {
        ("PED-1001", Claim.REGRET): Verdict.IN_TIME,
        ("PED-2001", Claim.DEFECT): Verdict.IN_TIME,
        ("PED-5001", Claim.REGRET): Verdict.NOT_APPLICABLE,
        ("PED-6001", Claim.REGRET): Verdict.EXPIRED,
        ("PED-7001", Claim.DEFECT): Verdict.ESCALATE,
    }
    for day in range(366):
        now = NOW + timedelta(days=day)
        orders = {o.order_id: o for o in build(now)[1]}
        for (order_id, claim), verdict in expected.items():
            o = orders[order_id]
            case = DeadlineCase(claim, o.channel, o.durable, o.delivered_on, local_date(now))
            assert check_deadline(case).verdict is verdict, (day, order_id)


def test_persona_ids_are_unique():
    ids = [o.order_id for p in PERSONAS for o in p.orders]
    assert len(ids) == len(set(ids))
    assert len({p.customer_id for p in PERSONAS}) == len(PERSONAS)


def test_same_key_cannot_be_committed_twice(gateway, expires_at):
    change = Change(
        "idem-dup-0001",
        "h",
        Outcome(Decision.REFUSED, "x"),
        AuditEntry(NOW, Actor.SYSTEM, "test"),
        expires_at,
    )
    gateway.commit(SESSION, change)
    with pytest.raises(IdempotencyKeyTaken):
        gateway.commit(SESSION, change)
    assert len(gateway.list_audit(SESSION)) == 1
