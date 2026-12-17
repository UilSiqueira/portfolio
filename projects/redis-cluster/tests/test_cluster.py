"""The formed cluster (`make up`): its shape, how keys find their node, and why some
multi-key commands need hash tags."""

import pytest
from redis.exceptions import ClusterCrossSlotError, MovedError

from rcluster import NODES, SLOTS, bootstrap
from rcluster.topology import connect, problems, read

pytestmark = pytest.mark.cluster


def test_three_primaries_in_three_azs_each_with_a_replica_elsewhere(formed):
    nodes = read()
    primaries = [n for n in nodes if n.role == "primary"]
    assert len(nodes) == 6 and len(primaries) == 3
    assert {n.az for n in primaries} == {"az-a", "az-b", "az-c"}
    assert sum(last - first + 1 for n in primaries for first, last in n.slots) == SLOTS
    assert all(n.health == "online" for n in nodes)
    assert problems(nodes) == []  # every slot owned, every replica online and in another AZ


def test_keys_spread_over_the_three_primaries(rc):
    for n in range(300):
        rc.set(f"{rc.prefix}key:{n}", n)
    per_node = {node.name: sum(1 for _ in rc.get_redis_connection(node)
                               .scan_iter(match=f"{rc.prefix}*", count=1000))
                for node in rc.get_primaries()}  # fmt: skip
    assert sum(per_node.values()) == 300
    assert all(count > 50 for count in per_node.values()), per_node  # about 100 each


def test_a_node_that_does_not_own_the_slot_answers_moved(rc):
    """What the cluster client handles for us: the node names the owner."""
    key = f"{rc.prefix}order:42"
    rc.set(key, "paid")
    owner = rc.get_node_from_key(key)
    stranger = next(n for n in rc.get_primaries() if n.name != owner.name)
    with pytest.raises(MovedError) as moved:  # the reply was "MOVED <slot> <owner>"
        connect(stranger.name).get(key)
    assert moved.value.slot_id == rc.keyslot(key)
    assert f"{moved.value.host}:{moved.value.port}" == owner.name
    assert connect(owner.name).get(key) == "paid"


def test_multi_key_commands_need_hash_tags(rc):
    """Keys in different slots cannot be used together (CROSSSLOT). A hash tag, the part
    in braces, is all that is hashed: keys that share it share a slot."""
    plain = [f"{rc.prefix}user:1:hits", f"{rc.prefix}user:1:quota"]
    tagged = [f"{{{rc.prefix}user:1}}:hits", f"{{{rc.prefix}user:1}}:quota"]
    assert rc.keyslot(plain[0]) != rc.keyslot(plain[1])
    assert rc.keyslot(tagged[0]) == rc.keyslot(tagged[1])

    owner = connect(rc.get_node_from_key(plain[0]).name)
    with pytest.raises(ClusterCrossSlotError):  # "CROSSSLOT Keys in request don't hash..."
        owner.execute_command("MSET", plain[0], 1, plain[1], 2)
    tagged_owner = connect(rc.get_node_from_key(tagged[0]).name)
    assert tagged_owner.execute_command("MSET", tagged[0], 1, tagged[1], 2)
    assert rc.mget(tagged) == ["1", "2"]


def test_a_replica_serves_reads_only_after_readonly(rc):
    """Replicas redirect to their primary unless the connection says READONLY: a read
    from a replica may be a little behind (replication is asynchronous)."""
    key = f"{rc.prefix}page:home"
    rc.set(key, "v1")
    primary = rc.get_node_from_key(key)
    primary_id = connect(primary.name).execute_command("CLUSTER MYID")
    replica_addr = next(n.addr for n in read() if n.primary == primary_id)
    replica = connect(replica_addr)
    connect(primary.name).execute_command("WAIT", 1, 1000)  # the replica has the write
    with pytest.raises(MovedError):
        replica.get(key)
    replica.execute_command("READONLY")
    assert replica.get(key) == "v1"


def test_the_bootstrap_on_a_formed_cluster_changes_nothing(formed, capsys):
    before = {n.addr: (n.id, n.role, n.primary) for n in read()}
    assert bootstrap.main([]) == 0
    assert "already formed" in capsys.readouterr().out
    assert {n.addr: (n.id, n.role, n.primary) for n in read()} == before
    assert all(connect(a).ping() for a in NODES)
