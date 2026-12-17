"""What `problems()` reports for a topology, without Docker."""

from rcluster.topology import Node, _pairs, problems


def topology(placement="right", **change):
    """Three primaries and their replicas, as `read()` returns them."""
    ranges = [(0, 5460), (5461, 10922), (10923, 16383)]
    follows = {"right": (1, 2, 0), "wrong": (0, 1, 2)}[placement]  # replica seat -> primary
    azs = ("az-a", "az-b", "az-c")
    nodes = [Node(f"p{i}", f"10.0.0.1{i}:6379", azs[i], "primary", "online", slots=[ranges[i]])
             for i in range(3)]  # fmt: skip
    nodes += [Node(f"r{i}", f"10.0.0.2{i}:6379", azs[i], "replica", "online",
                   primary=f"p{follows[i]}") for i in range(3)]  # fmt: skip
    for node_id, fields in change.items():
        node = next(n for n in nodes if n.id == node_id)
        for name, value in fields.items():
            setattr(node, name, value)
    return nodes


def test_a_healthy_cluster_with_the_right_placement_has_no_problems():
    assert problems(topology()) == []


def test_each_replica_in_its_primarys_az_is_reported():
    found = problems(topology("wrong"))
    assert len(found) == 3 and all("in its primary's AZ" in f for f in found)


def test_slots_with_no_owner_are_counted():
    found = problems(topology(p1={"slots": []}))
    assert found == ["5462 slots have no primary"]


def test_a_primary_whose_replica_is_down_is_reported():
    found = problems(topology(r2={"health": "fail"}))  # r2 follows p0 in the right plan
    assert found == ["primary 10.0.0.10:6379 has no healthy replica"]


def test_a_node_that_does_not_answer_is_not_blamed_for_its_az():
    assert problems(topology("wrong", r0={"az": None}, r1={"az": None}, r2={"az": None})) == []


def test_resp2_and_resp3_maps_read_the_same():
    assert _pairs(["id", "x", "role", "master"]) == _pairs({"id": "x", "role": "master"})
