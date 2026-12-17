"""Where each node goes: which nodes are primaries, which slots they own, and which
primary each replica follows. Pure functions: no I/O.

Redis Cluster places nothing by AZ (`valkey-cli --cluster create` only avoids putting a
replica on its primary's host). So the plan does it, as section 1 of `PLAN.md` draws:

             az-a              az-b              az-c
    primary  A                 B                 C
    replica  of C              of A              of B

Losing one AZ then loses one primary and one replica, never a primary with its only
replica: the replica of the lost primary is alive in the next AZ and is promoted.

`wrong` puts each replica in its primary's AZ, for the demo's "wrong placement" button:
losing that AZ loses a whole shard, and its slots have no owner.
"""

from dataclasses import dataclass
from typing import Literal

from rcluster import SLOTS

Placement = Literal["right", "wrong"]


@dataclass(frozen=True)
class Seat:
    addr: str  # ip:port
    az: str


@dataclass(frozen=True)
class Shard:
    primary: Seat
    replica: Seat
    slots: tuple[int, int]  # first and last, inclusive


def slot_ranges(shards: int, slots: int = SLOTS) -> list[tuple[int, int]]:
    """Contiguous ranges that cover every slot once, sizes differing by at most one."""
    size, extra = divmod(slots, shards)
    ranges, first = [], 0
    for n in range(shards):
        last = first + size + (1 if n < extra else 0) - 1
        ranges.append((first, last))
        first = last + 1
    return ranges


def plan(nodes: list[Seat], placement: Placement = "right") -> list[Shard]:
    """One shard per AZ: its first node (by address) is the primary; the second node of
    each AZ replicates the primary of the previous AZ (`right`) or of its own (`wrong`)."""
    zones = sorted({n.az for n in nodes})
    by_zone = {az: sorted((n for n in nodes if n.az == az), key=lambda n: n.addr) for az in zones}
    if len(zones) < 2 or any(len(seats) != 2 for seats in by_zone.values()):
        raise ValueError(f"need two nodes in each of at least two AZs, got {by_zone}")
    primaries = [by_zone[az][0] for az in zones]
    replicas = [by_zone[az][1] for az in zones]
    ranges = slot_ranges(len(zones))
    shards = []
    for i, primary in enumerate(primaries):
        # right: the replica that follows primary i sits in the next AZ (i + 1)
        follower = replicas[(i + 1) % len(zones)] if placement == "right" else replicas[i]
        shards.append(Shard(primary, follower, ranges[i]))
    return shards
