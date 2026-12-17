"""Live resharding: move a range of slots, with their keys, from one primary to another
while clients keep using them. Two ways, so the demo can compare them under the same load:

- **legacy** (`CLUSTER SETSLOT` + `MIGRATE`, what `valkey-cli --cluster reshard` does):
  the target is set IMPORTING and the source MIGRATING; the keys move in batches with
  `MIGRATE`; then both are told the new owner (`SETSLOT NODE`). In between, a client
  asking the source for a key that already left gets `ASK`: it sends `ASKING` and the
  command to the target, once, without updating its slot map. A command over several
  keys of a slot, some moved and some not, gets `TRYAGAIN`.
  The CLI does this slot by slot. Here the whole range is opened, emptied, then closed:
  this demo's slots hold a few keys each, so one slot would move in about a millisecond
  and no client would ever see the in-between state that a real slot of millions of keys
  is in for seconds.
- **atomic** (`CLUSTER MIGRATESLOTS`, Valkey 9.0+): the source sends a snapshot of the
  slots to the target over a replication-like link, then the writes made meanwhile,
  pauses writes briefly to catch up, and the target takes ownership. Clients see only
  `MOVED`, after the switch. Progress is read from `CLUSTER GETSLOTMIGRATIONS`.

`to_plan` moves every slot back to the shard the placement plan gives it, so a reshard
can always be undone (`chaos.rebalance` calls it).
"""

import contextlib
import time
from dataclasses import dataclass

import redis

from rcluster.topology import _pairs, connect, read

METHODS = ("legacy", "atomic")
BATCH = 100  # keys per MIGRATE


@dataclass
class Moved:
    method: str
    first: int
    last: int
    source: str
    target: str
    keys: int  # keys the slots held when the move started
    seconds: float


def owner_of(slot: int, nodes=None) -> str:
    """The client address of the primary serving `slot` now."""
    for n in nodes or read(zones=False):
        if n.serving and any(a <= slot <= b for a, b in n.slots):
            return n.addr
    raise RuntimeError(f"no primary serves slot {slot}")


def _id(node: redis.Redis) -> str:
    return node.execute_command("CLUSTER MYID")


def _count(node: redis.Redis, first: int, last: int) -> int:
    pipe = node.pipeline(transaction=False)
    for slot in range(first, last + 1):
        pipe.execute_command("CLUSTER COUNTKEYSINSLOT", slot)
    return sum(pipe.execute())


def _each_slot(node: redis.Redis, first: int, last: int, *args) -> None:
    """`CLUSTER SETSLOT <slot> *args` for every slot of the range, one command at a time.
    Each one saves the node's cluster config with an fsync (about 2 ms here): pipelined,
    a thousand of them would hold the node for seconds, with its clients waiting; one at
    a time, the node serves its clients in between."""
    for slot in range(first, last + 1):
        node.execute_command("CLUSTER SETSLOT", slot, *args)


def legacy(source: str, target: str, first: int, last: int, batch: int = BATCH,
           others: tuple[str, ...] = ()) -> Moved:  # fmt: skip
    """SETSLOT and MIGRATE. `others`: the other primaries, told the new owner too so they
    redirect straight to it (they would learn it from the cluster bus anyway)."""
    started = time.monotonic()
    src, dst = connect(source, timeout=10), connect(target, timeout=10)
    src_id, dst_id = _id(src), _id(dst)
    keys = _count(src, first, last)
    host, port = target.rsplit(":", 1)
    # The target first: when the source starts answering ASK, the target must accept.
    _each_slot(dst, first, last, "IMPORTING", src_id)
    _each_slot(src, first, last, "MIGRATING", dst_id)
    for slot in range(first, last + 1):
        while found := src.execute_command("CLUSTER GETKEYSINSLOT", slot, batch):
            src.execute_command("MIGRATE", host, int(port), "", 0, 5000, "KEYS", *found)
    # The target first again: when the source answers MOVED, the target must own the slot.
    _each_slot(dst, first, last, "NODE", dst_id)
    _each_slot(src, first, last, "NODE", dst_id)
    for other in others:
        with contextlib.suppress(redis.RedisError):
            _each_slot(connect(other), first, last, "NODE", dst_id)
    return Moved("legacy", first, last, source, target, keys, time.monotonic() - started)


def migrations(node: redis.Redis) -> list[dict]:
    return [_pairs(entry) for entry in node.execute_command("CLUSTER GETSLOTMIGRATIONS")]


def atomic(source: str, target: str, first: int, last: int, timeout: float = 120.0) -> Moved:
    """One `CLUSTER MIGRATESLOTS`, then poll the source until the job ends."""
    started = time.monotonic()
    src, dst = connect(source, timeout=10), connect(target, timeout=10)
    keys = _count(src, first, last)
    before = {m["name"] for m in migrations(src)}
    src.execute_command("CLUSTER MIGRATESLOTS", "SLOTSRANGE", first, last, "NODE", _id(dst))
    deadline = time.monotonic() + timeout
    while True:
        job = next((m for m in migrations(src) if m["name"] not in before), None)
        if job and job["state"] in ("success", "failed", "cancelled"):
            if job["state"] != "success":
                raise RuntimeError(f"slot migration {job['state']}: {job.get('message')}")
            break
        if time.monotonic() > deadline:
            src.execute_command("CLUSTER CANCELSLOTMIGRATIONS", "ALL")
            raise TimeoutError(f"slot migration {first}-{last} not done in {timeout} s")
        time.sleep(0.02)
    return Moved("atomic", first, last, source, target, keys, time.monotonic() - started)


def move(method: str, source: str, target: str, first: int, last: int) -> Moved:
    if method not in METHODS:
        raise ValueError(f"method: {' or '.join(METHODS)}")
    if not 0 <= first <= last <= 16383:
        raise ValueError("slots: 0 to 16383")
    if method == "legacy":
        others = tuple(n.addr for n in read(zones=False)
                       if n.serving and n.addr not in (source, target))  # fmt: skip
        return legacy(source, target, first, last, others=others)
    return atomic(source, target, first, last)


def stray(shards, nodes=None) -> list[tuple[int, int, str, str]]:
    """Slot ranges served by another primary than their planned pair's: (first, last,
    owner now, the pair's primary now)."""
    nodes = nodes or read(zones=False)
    by_addr = {n.addr: n for n in nodes}
    found = []
    for shard in shards:
        pair = {shard.primary.addr, shard.replica.addr}
        home = next((a for a in sorted(pair) if a in by_addr and by_addr[a].serving), None)
        if home is None:
            continue
        lo, hi = shard.slots
        for n in nodes:
            if n.serving and n.addr not in pair:
                found += [(max(a, lo), min(b, hi), n.addr, home)
                          for a, b in n.slots if a <= hi and b >= lo]  # fmt: skip
    return found


def to_plan(shards, timeout: float = 120.0) -> int:
    """Move every stray slot range back to its planned pair's primary (atomic); returns
    how many ranges moved."""
    ranges = stray(shards)
    for first, last, owner, home in ranges:
        atomic(owner, home, first, last, timeout=timeout)
    return len(ranges)
