"""Form the cluster from 6 empty nodes, placing each replica by AZ (`placement.py`).

    python -m rcluster.bootstrap                    # form it, or check it is formed
    python -m rcluster.bootstrap --reset wrong      # wipe and form with the wrong placement

Steps: every node meets the first one; each primary takes its slot range; once every
node knows the other five, each replica follows its primary (`CLUSTER REPLICATE`); then
wait until every node says `cluster_state:ok` and every replica is in sync. Running it on
a formed cluster changes nothing.
"""

import argparse
import contextlib
import sys
import time

import redis

from rcluster import NODES
from rcluster.placement import Placement, Seat, Shard, plan
from rcluster.topology import connect, problems, read, zone_of


def seats(addrs=NODES) -> list[Seat]:
    found = []
    for addr in addrs:
        az = zone_of(addr)
        if az is None:
            raise RuntimeError(f"{addr} does not answer or has no availability-zone")
        found.append(Seat(addr, az))
    return found


def bus_address(addr: str) -> tuple[str, str]:
    """Where the other nodes reach this one: its `cluster-announce-ip` (the bus network in
    compose.yaml), else the address clients use."""
    host, port = addr.rsplit(":", 1)
    announced = connect(addr).config_get("cluster-announce-ip").get("cluster-announce-ip")
    return announced or host, port


def cluster_info(addr: str) -> dict:
    """`CLUSTER INFO` as a dict (redis-py parses it)."""
    return connect(addr).execute_command("CLUSTER INFO")


def formed(addrs=NODES) -> bool:
    info = cluster_info(addrs[0])
    return info["cluster_state"] == "ok" and int(info["cluster_known_nodes"]) == len(addrs)


def reset(addrs=NODES) -> None:
    """Forget the cluster on every node and drop its data (replicas first)."""
    for addr in addrs:
        node = connect(addr)
        if node.info("replication")["role"] == "master":
            node.flushall()
    for addr in addrs:
        connect(addr).execute_command("CLUSTER RESET", "HARD")
    # A replica that still held keys (its primary's FLUSHALL had not reached it: a node just
    # back, its link not up yet) empties itself and writes the CLUSTER RESET to its AOF.
    # Valkey 9.1.5 fails replaying it at the next start; with keys loaded, on an assertion,
    # and the node restarts forever. A rewrite now leaves the AOF of an empty node.
    for addr in addrs:
        with contextlib.suppress(redis.ResponseError):  # one already running will do
            connect(addr).bgrewriteaof()
    _until(lambda: all(_rewritten(a) for a in addrs), 30, "the AOF rewritten")


def _rewritten(addr: str) -> bool:
    info = connect(addr).info("persistence")
    return not info["aof_rewrite_in_progress"] and not info["aof_rewrite_scheduled"]


def form(shards: list[Shard], timeout: float = 30.0) -> None:
    addrs = [s.primary.addr for s in shards] + [s.replica.addr for s in shards]
    first = connect(addrs[0])
    for addr in addrs[1:]:
        first.execute_command("CLUSTER MEET", *bus_address(addr))
    for shard in shards:
        connect(shard.primary.addr).execute_command("CLUSTER ADDSLOTSRANGE", *shard.slots)
    _until(lambda: all(int(cluster_info(a)["cluster_known_nodes"]) == len(addrs) for a in addrs),
           timeout, "every node to know the others")  # fmt: skip
    for shard in shards:
        primary_id = connect(shard.primary.addr).execute_command("CLUSTER MYID")
        connect(shard.replica.addr).execute_command("CLUSTER REPLICATE", primary_id)
    _until(lambda: all(cluster_info(a)["cluster_state"] == "ok" for a in addrs),
           timeout, "cluster_state:ok on every node")  # fmt: skip
    _until(lambda: all(connect(s.replica.addr).info("replication").get("master_link_status")
                       == "up" for s in shards), timeout, "every replica in sync")  # fmt: skip
    _until(lambda: all(n.health == "online" for n in read(addrs)), timeout,
           "every node online in the cluster's view")  # fmt: skip


def _until(check, timeout: float, what: str) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if check():
                return
        except redis.RedisError:
            pass
        if time.monotonic() > deadline:
            raise TimeoutError(f"waited {timeout:.0f} s for {what}")
        time.sleep(0.2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset", choices=["right", "wrong"],
                        help="wipe the cluster and form it again with this placement")  # fmt: skip
    args = parser.parse_args(argv)
    started = time.monotonic()
    if args.reset:
        reset()
    if args.reset or not formed():
        placement: Placement = args.reset or "right"
        form(plan(seats(), placement))
        print(f"formed ({placement} placement) in {time.monotonic() - started:.1f} s")
    else:
        print("already formed")
    nodes = read()
    by_id = {n.id: n for n in nodes}
    for node in nodes:
        what = (" ".join(f"slots {a}-{b}" for a, b in node.slots) if node.role == "primary"
                else f"follows {by_id[node.primary].addr} ({by_id[node.primary].az})"
                if node.primary in by_id else "follows nobody")  # fmt: skip
        print(f"  {node.addr:<16} {node.az:<5} {node.role:<8} {node.health:<7} {what}")
    issues = problems(nodes)
    for issue in issues:
        print(f"  problem: {issue}")
    return 1 if issues and args.reset != "wrong" else 0  # wrong placement is on purpose


if __name__ == "__main__":
    sys.exit(main())
