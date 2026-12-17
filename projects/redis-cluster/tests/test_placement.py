"""The placement plan, without Docker."""

import pytest

from rcluster import SLOTS
from rcluster.placement import Seat, plan, slot_ranges

AZS = ("az-a", "az-b", "az-c")
NODES = [Seat(f"10.0.0.{row}{n}:6379", az) for row in (1, 2) for n, az in enumerate(AZS, 1)]


@pytest.mark.parametrize("shards", [1, 2, 3, 5, 7])
def test_slot_ranges_cover_every_slot_once(shards):
    ranges = slot_ranges(shards)
    assert ranges[0][0] == 0 and ranges[-1][1] == SLOTS - 1
    assert all(b[0] == a[1] + 1 for a, b in zip(ranges, ranges[1:], strict=False))
    sizes = [last - first + 1 for first, last in ranges]
    assert sum(sizes) == SLOTS and max(sizes) - min(sizes) <= 1


def test_right_placement_never_puts_a_replica_in_its_primarys_az():
    shards = plan(NODES, "right")
    assert {s.primary.az for s in shards} == {"az-a", "az-b", "az-c"}  # one primary per AZ
    assert all(s.replica.az != s.primary.az for s in shards)
    # as PLAN.md draws it: az-a holds the replica of C, az-b of A, az-c of B
    assert {s.replica.az: s.primary.az for s in shards} == {
        "az-a": "az-c", "az-b": "az-a", "az-c": "az-b"}  # fmt: skip
    seats = [s.primary for s in shards] + [s.replica for s in shards]
    assert sorted(seats, key=lambda s: s.addr) == sorted(NODES, key=lambda s: s.addr)


def test_losing_any_az_leaves_every_shard_a_live_node():
    shards = plan(NODES, "right")
    for lost in ("az-a", "az-b", "az-c"):
        assert all(s.primary.az != lost or s.replica.az != lost for s in shards)


def test_wrong_placement_puts_each_replica_with_its_primary():
    shards = plan(NODES, "wrong")
    assert all(s.replica.az == s.primary.az for s in shards)
    lost = shards[1].primary.az  # that AZ takes the whole shard with it
    assert any(s.primary.az == lost and s.replica.az == lost for s in shards)


def test_plan_needs_two_nodes_in_each_az():
    with pytest.raises(ValueError, match="two nodes"):
        plan(NODES[:5])
