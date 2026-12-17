"""What the cluster looks like now: each node's role, AZ, health and slots, read from the
nodes themselves (`CLUSTER SHARDS` for roles and slots, `INFO server` for each node's
`availability_zone`)."""

from dataclasses import dataclass, field

import redis

from rcluster import NODES, SLOTS


@dataclass
class Node:
    id: str
    addr: str
    az: str | None  # None while the node does not answer
    role: str  # "primary" or "replica"
    health: str  # "online", "fail" or "loading", as the cluster sees it (the docs say "failed")
    primary: str | None = None  # a replica's primary (node id)
    slots: list[tuple[int, int]] = field(default_factory=list)

    @property
    def serving(self) -> bool:
        """A primary the cluster has not marked failed. A dead primary whose replica took
        over is still listed, as a primary with the shard's slots, until it comes back."""
        return self.role == "primary" and self.health not in ("fail", "failed")


def connect(addr: str, timeout: float = 2.0) -> redis.Redis:
    host, port = addr.rsplit(":", 1)
    return redis.Redis(host=host, port=int(port), decode_responses=True,
                       socket_timeout=timeout, socket_connect_timeout=timeout)  # fmt: skip


def zone_of(addr: str) -> str | None:
    try:
        return connect(addr).info("server").get("availability_zone")
    except redis.RedisError:
        return None


def read(addrs: tuple[str, ...] | list[str] = NODES, zones: bool = True,
         timeout: float = 2.0) -> list[Node]:  # fmt: skip
    """The cluster as the first node that answers sees it. `zones=False` skips asking each
    node for its AZ (a client refreshing its slot map needs only the owners)."""
    shards = None
    for addr in addrs:
        try:
            shards = connect(addr, timeout).execute_command("CLUSTER SHARDS")
            break
        except redis.RedisError:
            continue
    if shards is None:
        raise ConnectionError(f"no node answers among {list(addrs)}")
    nodes = []
    for shard in shards:
        shard = _pairs(shard)
        slots = shard["slots"]
        ranges = [(int(slots[i]), int(slots[i + 1])) for i in range(0, len(slots), 2)]
        # A node that left (reset) stays listed, failed and with no port, until forgotten.
        members = [m for m in map(_pairs, shard["nodes"]) if "port" in m]
        primary = next((m["id"] for m in members if m["role"] == "master"), None)
        for m in members:
            addr = f"{m['ip']}:{m['port']}"
            is_primary = m["role"] == "master"
            nodes.append(Node(id=m["id"], addr=addr, az=zone_of(addr) if zones else None,
                              role="primary" if is_primary else "replica",
                              health=m["health"],
                              primary=None if is_primary else primary,
                              slots=ranges if is_primary else []))  # fmt: skip
    return sorted(nodes, key=lambda n: n.addr)


def problems(nodes: list[Node]) -> list[str]:
    """What is wrong with a topology: slots no primary owns, a primary with no healthy
    replica, a replica in its primary's AZ."""
    found = []
    covered = sum(last - first + 1 for n in nodes if n.serving for first, last in n.slots)
    if covered != SLOTS:
        found.append(f"{SLOTS - covered} slots have no primary")
    by_id = {n.id: n for n in nodes}
    for primary in (n for n in nodes if n.serving and n.slots):
        replicas = [n for n in nodes if n.primary == primary.id]
        if not any(r.health == "online" for r in replicas):
            found.append(f"primary {primary.addr} has no healthy replica")
    for replica in (n for n in nodes if n.role == "replica" and n.primary in by_id):
        primary = by_id[replica.primary]
        if replica.az and replica.az == primary.az:
            found.append(f"replica {replica.addr} is in its primary's AZ ({replica.az})")
    return found


def _pairs(value) -> dict:
    """RESP2 replies a map as a flat list; RESP3 as a dict."""
    if isinstance(value, dict):
        return value
    return {value[i]: value[i + 1] for i in range(0, len(value), 2)}
