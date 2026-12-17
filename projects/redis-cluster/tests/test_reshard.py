"""Live resharding under write traffic: slots move from B's primary to C's with their keys,
the writers follow the redirects, and no acknowledged write is lost. The legacy move
(`SETSLOT` + `MIGRATE`) sends writers `ASK`; the atomic one (`CLUSTER MIGRATESLOTS`) only
`MOVED`, once the target owns the slots."""

import pytest
from redis.crc import key_slot

from rcluster import bootstrap, chaos, reshard
from rcluster.placement import plan
from rcluster.topology import problems, read
from rcluster.traffic import RANGES, Traffic

B1, C1 = "10.77.0.12:6379", "10.77.0.13:6379"


def test_stray_slots_are_found_by_range():
    from rcluster.placement import Seat, Shard
    from rcluster.topology import Node

    a, b = Seat("10.0.0.1:6379", "az-a"), Seat("10.0.0.2:6379", "az-b")
    a2, b2 = Seat("10.0.0.3:6379", "az-b"), Seat("10.0.0.4:6379", "az-a")
    shards = [Shard(a, a2, (0, 99)), Shard(b, b2, (100, 199))]
    nodes = [Node("1", a.addr, None, "primary", "online", slots=[(0, 49), (150, 199)]),
             Node("3", a2.addr, None, "replica", "online", primary="1"),
             Node("2", b.addr, None, "primary", "online", slots=[(50, 149)]),
             Node("4", b2.addr, None, "replica", "online", primary="2")]  # fmt: skip
    # (first, last, served by, goes back to)
    assert reshard.stray(shards, nodes) == [(50, 99, b.addr, a.addr), (150, 199, a.addr, b.addr)]
    # After a failover the pair's other node is its primary: the slots go back there.
    nodes[0].role, nodes[1].role, nodes[1].slots = "replica", "primary", nodes[0].slots
    nodes[0].slots = []
    assert reshard.stray(shards, nodes)[1] == (150, 199, a2.addr, b.addr)


@pytest.fixture
def cluster(formed, rc):
    chaos.restore("right")
    yield rc
    chaos.restore("right")
    assert problems(read()) == []


def _move_under_traffic(prefix: str, method: str):
    """B's top 1,000 slots, as the storm moves them, to C's primary, under traffic. With 60
    keys on B, some are in them (none: about one chance in 200,000)."""
    with Traffic(prefix, wait=True, keys_per_shard=60) as traffic:
        first, last = RANGES[1][1] - 999, RANGES[1][1]
        moving = [k for k in traffic.shard_keys["B"] if first <= key_slot(k.encode()) <= last]
        chaos.wait_for(lambda: traffic.serving("B"), 10, "traffic on B")
        moved = reshard.move(method, B1, C1, first, last)
        # Each writer learns the new owner from a MOVED, the next time it writes a moved key.
        chaos.wait_for(lambda: traffic.redirects["B"]["moved"] > 0, 10, "a MOVED")
        chaos.wait_for(lambda: traffic.serving("B"), 10, "B serving after the move")
    assert reshard.owner_of(first) == C1 and reshard.owner_of(first - 1) == B1
    return traffic.report(), moved, moving


@pytest.mark.cluster
def test_a_legacy_move_sends_writers_ask_and_loses_nothing(cluster):
    report, moved, moving = _move_under_traffic(cluster.prefix, "legacy")
    assert moving and moved.keys >= len(moving)
    assert report.redirects["B"].get("ask", 0) > 0  # writes to keys that had already left
    assert report.failed == 0
    assert report.lost == {"A": 0, "B": 0, "C": 0} and report.lost_confirmed == 0
    assert chaos.rebalance("right") == "slots"  # and back, with the data
    assert reshard.stray(plan(bootstrap.seats(), "right")) == []


@pytest.mark.cluster
def test_an_atomic_move_sends_writers_no_ask_and_loses_nothing(cluster):
    report, moved, moving = _move_under_traffic(cluster.prefix, "atomic")
    assert moving and moved.keys >= len(moving)
    assert report.redirects["B"].get("ask", 0) == 0
    assert report.redirects["B"].get("moved", 0) > 0  # each writer learns the new owner once
    assert report.failed == 0
    assert report.lost == {"A": 0, "B": 0, "C": 0} and report.lost_confirmed == 0
