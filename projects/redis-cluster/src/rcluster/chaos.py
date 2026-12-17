"""Break the compose cluster on purpose, and put it back.

- `kill` / `start` a node (`docker kill`: a crash, no goodbye to the others);
- `isolate` / `heal` a node: cut it off the `bus` network, so it cannot see the other
  nodes while clients can still reach it (a network partition);
- `zone_down` / `zone_up`: every node of one AZ at once;
- `restore`: every node running and connected, then each shard's slots and primary back
  where the placement plan puts them (slots moved by `reshard.py`, `CLUSTER FAILOVER`;
  both keep the data), or a fresh cluster if the layout cannot be restored that way.

Docker is driven through its CLI here, from the host, for the tests. The storm (the demo's
load run) goes through `faults.py`, a separate service that alone holds the Docker socket,
and uses only the Redis half here: `settle` and `rebalance`.
"""

import json
import subprocess
import time
from dataclasses import dataclass

import redis

from rcluster import NODES, bootstrap, reshard
from rcluster.placement import Placement, plan
from rcluster.topology import connect, read

PROJECT = "rcluster"
BUS = f"{PROJECT}_bus"
CLIENTS = f"{PROJECT}_clients"


@dataclass(frozen=True)
class Container:
    name: str
    addr: str  # what clients use, ip:port
    az: str


def _docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def containers() -> dict[str, Container]:
    """The Valkey nodes of the compose project, by client address."""
    names = _docker("ps", "-a", "--filter", f"label=com.docker.compose.project={PROJECT}",
                    "--filter", "label=az", "--format", "{{.Names}}").split()  # fmt: skip
    found = {}
    for info in json.loads(_docker("inspect", *names)):
        net = info["NetworkSettings"]["Networks"][CLIENTS]
        addr = f"{(net.get('IPAMConfig') or {}).get('IPv4Address') or net['IPAddress']}:6379"
        found[addr] = Container(info["Name"].lstrip("/"), addr, info["Config"]["Labels"]["az"])
    return found


def kill(addr: str) -> None:
    _docker("kill", containers()[addr].name)


def start(addr: str) -> None:
    _docker("start", containers()[addr].name)


def isolate(addr: str) -> None:
    _docker("network", "disconnect", BUS, containers()[addr].name)


def heal(addr: str) -> None:
    """Back on the bus, at the address the node announces to the others."""
    name = containers()[addr].name
    if BUS not in _networks(name):
        _docker("network", "connect", "--ip", bootstrap.bus_address(addr)[0], BUS, name)


def in_zone(az: str) -> list[str]:
    return sorted(a for a, c in containers().items() if c.az == az)


def zone_down(az: str) -> None:
    for addr in in_zone(az):
        kill(addr)


def zone_up(az: str) -> None:
    for addr in in_zone(az):
        start(addr)


def restore(placement: Placement = "right", timeout: float = 60.0) -> str:
    """Every node up and connected, each primary where the plan puts it. Returns what it
    did, as `rebalance` does."""
    found = containers()
    for c in found.values():
        if not _running(c.name):
            _docker("start", c.name)
        heal(c.addr)
    bootstrap._until(lambda: all(connect(a).ping() for a in NODES), timeout, "every node up")
    if any(bootstrap.cluster_info(a)["cluster_known_nodes"] == "1" for a in NODES):
        # A node left the cluster (reset): it knows only itself and never rejoins alone.
        bootstrap.reset()
        bootstrap.form(plan(bootstrap.seats(), placement))
        return "reset"
    settle(timeout)
    return rebalance(placement, timeout)


# The Redis-only half of `restore`, for a caller without Docker (the storm, in its
# container): someone else brought the nodes back; wait for the cluster, then put the
# primaries back where the plan puts them.


def settle(timeout: float = 60.0) -> None:
    """Wait until every node answers, sees the others and serves every slot."""
    bootstrap._until(lambda: all(connect(a).ping() for a in NODES), timeout, "every node up")
    bootstrap._until(lambda: _settled(), timeout, "every node online and cluster_state ok")


def layout() -> Placement | None:
    """The plan the cluster follows now ("right" or "wrong"), or None."""
    seats = bootstrap.seats()
    return next((p for p in ("right", "wrong") if _matches(plan(seats, p))), None)


def rebalance(placement: Placement = "right", timeout: float = 60.0) -> str:
    """Each shard's slots and primary where the plan puts them, the cluster settled.
    Returns what it did: "nothing"; "slots" (slots that another shard serves moved back,
    `reshard.to_plan`), "failover" (`CLUSTER FAILOVER` on each promoted replica's partner),
    or both, "slots, failover": the data is kept; or "reset" (another layout: a fresh,
    empty cluster)."""
    shards = plan(bootstrap.seats(), placement)
    if _matches(shards):
        return "nothing"
    if not _same_pairs(shards):
        bootstrap.reset()
        bootstrap.form(shards)
        return "reset"
    moved, failed_over = reshard.to_plan(shards, timeout), False
    for shard in shards:
        node = connect(shard.primary.addr)
        if node.info("replication")["role"] != "master":
            bootstrap._until(lambda n=node: _in_sync(n), timeout, "the replica in sync")
            node.execute_command("CLUSTER FAILOVER")
            failed_over = True
    bootstrap._until(lambda: _matches(shards) and _settled(), timeout, "the planned layout")
    did = ["slots"] * bool(moved) + ["failover"] * failed_over
    return ", ".join(did) or "nothing"


def _matches(shards) -> bool:
    nodes = {n.addr: n for n in read()}
    by_id = {n.id: n for n in nodes.values()}
    for shard in shards:
        primary, replica = nodes.get(shard.primary.addr), nodes.get(shard.replica.addr)
        if not primary or not replica or primary.role != "primary" or replica.role != "replica":
            return False
        if by_id.get(replica.primary) is not primary or primary.slots != [shard.slots]:
            return False
    return True


def _same_pairs(shards) -> bool:
    """Each planned pair is one shard now, whichever of the two is its primary."""
    nodes = read()
    shard_of = {n.addr: (n.id if n.role == "primary" else n.primary) for n in nodes}
    return all(shard_of.get(s.primary.addr) == shard_of.get(s.replica.addr) is not None
               for s in shards)  # fmt: skip


def _settled() -> bool:
    nodes = read()
    if len(nodes) != len(NODES) or any(n.health != "online" for n in nodes):
        return False
    return all(bootstrap.cluster_info(a)["cluster_state"] == "ok" for a in NODES)


def _in_sync(node: redis.Redis) -> bool:
    return node.info("replication").get("master_link_status") == "up"


def _running(name: str) -> bool:
    return _docker("inspect", "-f", "{{.State.Running}}", name).strip() == "true"


def _networks(name: str) -> set[str]:
    return set(json.loads(_docker("inspect", "-f", "{{json .NetworkSettings.Networks}}", name)))


def wait_for(check, timeout: float, what: str, every: float = 0.1) -> float:
    """Poll until `check()` is true (errors count as not yet); returns the seconds it took."""
    started = time.monotonic()
    while True:
        try:
            if check():
                return time.monotonic() - started
        except (redis.RedisError, RuntimeError):
            pass
        if time.monotonic() - started > timeout:
            raise TimeoutError(f"waited {timeout:.0f} s for {what}")
        time.sleep(every)
