"""Failures under write traffic: what the cluster stops serving, for how long, and which
acknowledged writes it loses. Each test breaks the compose cluster and puts it back."""

import pytest
from redis.crc import key_slot

from rcluster import bootstrap, chaos
from rcluster.topology import connect, problems, read
from rcluster.traffic import Traffic, shard_of

pytestmark = [pytest.mark.cluster, pytest.mark.chaos]

B1, C2 = "10.77.0.12:6379", "10.77.0.23:6379"  # primary B (az-b), its replica (az-c)


@pytest.fixture
def cluster(formed, rc):
    """The right placement before the test, and again after it, whatever the test broke."""
    chaos.restore("right")
    yield rc
    chaos.restore("right")
    assert problems(read()) == []


def role(addr: str) -> str:
    return connect(addr).info("replication")["role"]


def test_a_killed_primary_is_replaced_by_its_replica_and_no_confirmed_write_is_lost(cluster):
    with Traffic(cluster.prefix, wait=True) as traffic:
        chaos.wait_for(lambda: traffic.serving("B"), 10, "traffic on B")
        chaos.kill(B1)
        chaos.wait_for(lambda: traffic.failing("B"), 10, "writes to B failing")
        back = chaos.wait_for(lambda: traffic.serving("B"), 20, "B serving again")
        assert role(C2) == "master"  # the replica in az-c took over
        chaos.start(B1)
        chaos.wait_for(lambda: role(B1) == "slave", 30, "the old primary back as a replica")
    report = traffic.report()
    assert back < 15  # node timeout (5 s) + election + the clients' next map read
    assert report.lost_confirmed == 0 and report.lost == {"A": 0, "B": 0, "C": 0}
    assert set(report.errors["B"]) <= {"ConnectionError", "TimeoutError", "ClusterDownError"}
    # A and C never lost a node; at most a blink of CLUSTERDOWN while B had no primary
    assert report.outage("A") < 1 and report.outage("C") < 1


def test_a_partitioned_primary_acknowledges_writes_that_are_then_lost(cluster):
    """Cut off from the other nodes but not from its clients, primary B keeps saying OK
    until the node timeout; meanwhile its replica is promoted on the majority side. When
    the partition heals, B becomes a replica and throws those writes away. `WAIT 1`
    returned 0 for every one of them: a client that waits is never told they are safe."""
    with Traffic(cluster.prefix, wait=True) as traffic:
        chaos.wait_for(lambda: traffic.serving("B"), 10, "traffic on B")
        chaos.isolate(B1)
        cut = traffic.now()
        # Two clocks run from the cut: B1 refusing and C2 promoted, both about the node
        # timeout. Wait for both; heal too early and B1 never refuses (it is told by a
        # MOVED instead), and B's writers may still be acknowledged by the isolated B1.
        chaos.wait_for(lambda: traffic.failing("B"), 20, "the isolated primary refusing")
        chaos.wait_for(lambda: role(C2) == "master", 20, "the replica promoted")
        chaos.wait_for(lambda: traffic.serving("B"), 20, "B serving from the new primary")
        chaos.heal(B1)
        chaos.wait_for(lambda: role(B1) == "slave", 30, "the old primary demoted")
    report = traffic.report()
    assert report.lost["B"] > 0, report  # acknowledged, then gone
    assert report.lost["A"] == report.lost["C"] == 0
    assert report.lost_confirmed == 0  # nothing WAIT confirmed was lost
    assert "ClusterDownError" in report.errors["B"]  # the isolated primary stopped, in time
    first_refusal = min(row["t"] for row in report.timeline if row["err"].get("B"))
    assert first_refusal - cut > 4  # it took writes for about the node timeout


def test_losing_az_b_with_the_right_placement_keeps_every_slot_served(cluster):
    """az-b held primary B and the replica of A. B's replica (az-c) takes over; A keeps
    its primary. Every slot is served, but A and B now have one copy each: WAIT 1 can
    only be satisfied for C. That is why production runs two replicas per shard."""
    with Traffic(cluster.prefix, wait=True) as traffic:
        chaos.wait_for(lambda: all(traffic.serving(s) for s in "ABC"), 10, "traffic")
        chaos.zone_down("az-b")
        chaos.wait_for(lambda: traffic.failing("B"), 10, "writes to B failing")
        chaos.wait_for(lambda: traffic.serving("B", seconds=1), 20, "B serving again")
    report = traffic.report()
    assert report.lost_confirmed == 0
    assert report.outage("A") < 1 and report.outage("C") < 1
    with Traffic(cluster.prefix + "after:", wait=True) as after:
        chaos.wait_for(lambda: all(after.serving(s, 1) for s in "ABC"), 10, "traffic")
    confirmed = after.report().confirmed
    assert confirmed["A"] == confirmed["B"] == 0 and confirmed["C"] > 0


def test_losing_az_b_with_the_wrong_placement_stops_the_whole_cluster(cluster):
    """Each replica beside its primary: az-b takes shard B whole. With
    `cluster-require-full-coverage yes` no node serves anything until az-b is back."""
    assert chaos.restore("wrong") == "reset"
    with Traffic(cluster.prefix, wait=True) as traffic:
        chaos.wait_for(lambda: all(traffic.serving(s) for s in "ABC"), 10, "traffic")
        chaos.zone_down("az-b")
        chaos.wait_for(lambda: traffic.failing("A") and traffic.failing("C"), 20,
                       "A and C refusing too")  # fmt: skip
        for addr in ("10.77.0.11:6379", "10.77.0.13:6379"):
            assert connect(addr).execute_command("CLUSTER INFO")["cluster_state"] == "fail"
        chaos.zone_up("az-b")
        chaos.wait_for(lambda: all(traffic.serving(s, 1) for s in "ABC"), 30, "all back")
    report = traffic.report()
    assert "ClusterDownError" in report.errors["A"] and "ClusterDownError" in report.errors["C"]
    assert report.lost_confirmed == 0  # the nodes came back with their AOF


def test_the_shard_of_a_key_is_fixed_by_its_slot():
    assert shard_of(0) == "A" and shard_of(16383) == "C"
    assert shard_of(key_slot(b"{user:1}:hits")) == shard_of(key_slot(b"{user:1}:quota"))


def _aof_has_reset(addr: str) -> bool:
    name = chaos.containers()[addr].name
    aof = chaos._docker("exec", name, "sh", "-c", "cat /data/appendonlydir/*.incr.aof")
    return "RESET" in aof


def test_a_replica_reset_with_its_keys_still_starts_again(cluster):
    """Found when a storm test killed b1 and it never came back. A replica still holding
    keys when it is reset (its primary's FLUSHALL had not reached it) empties itself and
    writes the CLUSTER RESET to its AOF; Valkey 9.1.5 fails replaying it at the next
    start, and with keys loaded it stops on an assertion, again and again. The bootstrap
    rewrites every AOF after a reset."""
    c2 = connect(C2)
    c2.execute_command("CLUSTER FAILOVER")  # b1 becomes c2's replica
    chaos.wait_for(lambda: role(B1) == "slave", 20, "b1 a replica")
    keys = [k for k in (f"{cluster.prefix}{n}" for n in range(2000))
            if shard_of(key_slot(k.encode())) == "B"][:50]  # fmt: skip
    for key in keys:
        c2.set(key, "x")
    chaos.wait_for(lambda: connect(B1).dbsize() >= len(keys), 10, "the keys on b1")
    bootstrap.reset([B1])  # b1 alone, as a replica: no FLUSHALL first
    assert not _aof_has_reset(B1)
    chaos.kill(B1)
    chaos.start(B1)
    chaos.wait_for(lambda: connect(B1).ping(), 20, "b1 answering after a restart")
    # the fixture re-forms the cluster afterwards (b1 left it)
