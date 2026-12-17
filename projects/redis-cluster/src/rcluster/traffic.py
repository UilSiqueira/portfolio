"""Write traffic that remembers what the cluster acknowledged, to count what a failure
lost: "acknowledged × surviving writes".

Writers append unique ids to lists spread over the three shards (`RPUSH`). A write is
**acknowledged** when the primary says OK; with `wait`, it is **confirmed** only if
`WAIT 1` then reports that a replica has it. After the failure and the healing,
`report()` reads every list back from the new owners and counts the acknowledged ids
that are gone.

Writers are bound to one shard each (two per shard by default), like independent
clients: a shard that is down slows only its own writers.

Each writer keeps its own connection to each primary and routes by the slot map itself:
`WAIT` counts only the writes made on the connection that asks, and redis-py's cluster
client takes any pooled connection for each command. Routing is what a cluster client
does: send to the slot's owner; on `MOVED`, update that slot and retry there; on `ASK`
(the slot is moving and the key already left, `reshard.py`), send `ASKING` and the write
to the node named, once, keeping the map as it is; on `TRYAGAIN`, wait a moment and retry;
on a dead node or `CLUSTERDOWN`, count an error and reread the map. Redirects are counted
per shard (`redirects`).
"""

import bisect
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

import redis
from redis.backoff import NoBackoff
from redis.crc import key_slot
from redis.exceptions import AskError, MovedError, TryAgainError
from redis.retry import Retry

from rcluster import NODES
from rcluster.placement import slot_ranges
from rcluster.topology import read

SHARDS = "ABC"  # by slot range, as the plan cuts them; stays the same across failovers
RANGES = slot_ranges(len(SHARDS))
BUCKET = 0.1  # seconds per timeline bucket


def _connect(addr: str) -> redis.Redis:
    """One connection to one node, with no retries: a dead node must show as an error now,
    not after backoffs. It connects here, so a dead node raises here."""
    host, port = addr.rsplit(":", 1)
    return redis.Redis(host, int(port), decode_responses=True, socket_timeout=1,
                       socket_connect_timeout=0.5, retry=Retry(NoBackoff(), 0),
                       single_connection_client=True)  # fmt: skip


def _kind(error: redis.RedisError) -> str:
    """What a failed write ran into: ClusterDownError (the reply was CLUSTERDOWN),
    ConnectionError, TimeoutError...; for a reply redis-py has no class for, its code."""
    if type(error) is redis.ResponseError and str(error):
        return str(error).split()[0]
    return type(error).__name__


def shard_of(slot: int) -> str:
    return SHARDS[next(i for i, (first, last) in enumerate(RANGES) if first <= slot <= last)]


class SlotMap:
    """Which primary owns each slot, shared by the writers."""

    def __init__(self, addrs=NODES):
        self.addrs, self.lock = addrs, threading.Lock()
        self.firsts: list[int] = []
        self.owners: list[tuple[int, str]] = []
        self.read_at = 0.0
        self.refresh(force=True)

    def refresh(self, force: bool = False) -> None:
        """Reread the map from any node, at most twice a second."""
        with self.lock:
            if not force and time.monotonic() - self.read_at < 0.5:
                return
            self.read_at = time.monotonic()
        try:
            nodes = read(self.addrs, zones=False, timeout=0.5)
        except (ConnectionError, redis.RedisError):
            return
        ranges = sorted((first, last, n.addr) for n in nodes if n.role == "primary"
                        for first, last in n.slots)  # fmt: skip
        with self.lock:
            self.firsts = [first for first, _, _ in ranges]
            self.owners = [(last, addr) for _, last, addr in ranges]

    def owner(self, slot: int) -> str | None:
        with self.lock:
            i = bisect.bisect_right(self.firsts, slot) - 1
            if i < 0 or slot > self.owners[i][0]:
                return None
            return self.owners[i][1]

    def moved(self, slot: int, addr: str) -> None:
        """A `MOVED` names the new owner of one slot: patch just that slot."""
        with self.lock:
            i = bisect.bisect_right(self.firsts, slot) - 1
            first, (last, old) = self.firsts[i], self.owners[i]
            pieces = [(first, slot - 1, old), (slot, slot, addr), (slot + 1, last, old)]
            pieces = [(a, b, o) for a, b, o in pieces if a <= b]
            self.firsts[i : i + 1] = [a for a, _, _ in pieces]
            self.owners[i : i + 1] = [(b, o) for _, b, o in pieces]


@dataclass
class Report:
    acknowledged: int  # the primary said OK
    confirmed: dict[str, int]  # per shard: and WAIT said a replica has it (only with wait)
    failed: int  # errors: dead node, timeout, CLUSTERDOWN
    lost: dict[str, int]  # acknowledged ids missing afterwards, per shard
    lost_confirmed: int  # confirmed ids missing afterwards
    errors: dict[str, dict[str, int]]  # per shard: error kind -> count
    redirects: dict[str, dict[str, int]]  # per shard: "moved", "ask", "tryagain" -> count
    timeline: list[dict] = field(repr=False)  # per BUCKET: {"t", "ok": {shard: n}, "err": ...}

    def outage(self, shard: str) -> float:
        """Seconds from the shard's first error to its last one."""
        bad = [row["t"] for row in self.timeline if row["err"].get(shard)]
        return round(bad[-1] - bad[0] + BUCKET, 1) if bad else 0.0


class Traffic:
    def __init__(self, prefix: str, *, writers_per_shard: int = 2, keys_per_shard: int = 10,
                 wait: bool = False, wait_ms: int = 50, pause: float = 0.002,
                 observe: Callable[[str, str], None] | None = None,
                 redirected: Callable[[str, str], None] | None = None):  # fmt: skip
        """`observe(shard, outcome)` is called after each write, outcome "confirmed",
        "acknowledged" or "failed"; `redirected(shard, kind)` after each redirect, kind
        "moved", "ask" or "tryagain" (the storm's metrics)."""
        self.wait, self.wait_ms, self.pause, self.observe = wait, wait_ms, pause, observe
        self.redirected = redirected
        self.map = SlotMap()
        self.keys: list[str] = []
        per = defaultdict(list)
        for n in range(100_000):
            key = f"{prefix}w:{n}"
            if len(per[shard := shard_of(key_slot(key.encode()))]) < keys_per_shard:
                per[shard].append(key)
            if all(len(per[s]) == keys_per_shard for s in SHARDS):
                break
        self.keys = [k for s in SHARDS for k in per[s]]
        self.shard_keys = {s: per[s] for s in SHARDS}
        self.acked: dict[str, list[str]] = defaultdict(list)  # key -> acknowledged ids
        self.confirmed: dict[str, list[str]] = defaultdict(list)
        self.failed = 0
        self.errors: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.redirects: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.ok_at: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.err_at: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self._lock, self._stop = threading.Lock(), threading.Event()
        self._threads = [
            threading.Thread(target=self._write, args=(shard, w, writers_per_shard), daemon=True)
            for shard in SHARDS for w in range(writers_per_shard)
        ]  # fmt: skip
        self.started = 0.0

    def __enter__(self) -> "Traffic":
        self.started = time.monotonic()
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=10)

    def now(self) -> float:
        return time.monotonic() - self.started

    def serving(self, shard: str, seconds: float = 0.5) -> bool:
        """Writes to the shard succeeded in every bucket of the last `seconds`, none failed."""
        last = int(self.now() / BUCKET) - 1
        window = range(last - int(seconds / BUCKET) + 1, last + 1)
        with self._lock:
            return all(self.ok_at[b].get(shard) and not self.err_at[b].get(shard) for b in window)

    def failing(self, shard: str, seconds: float = 1.0) -> bool:
        """Some write to the shard failed in the last `seconds`."""
        last = int(self.now() / BUCKET)
        with self._lock:
            return any(self.err_at[b].get(shard)
                       for b in range(last - int(seconds / BUCKET), last + 1))  # fmt: skip

    def _write(self, shard: str, writer: int, writers: int) -> None:
        conns: dict[str, redis.Redis] = {}
        mine = self.shard_keys[shard][writer::writers] or self.shard_keys[shard]
        n = 0
        while not self._stop.is_set():
            key = mine[n % len(mine)]
            slot = key_slot(key.encode())
            item = f"{shard}{writer}-{n}"
            n += 1
            outcome, error = self._send(conns, shard, slot, key, item)
            bucket = int(self.now() / BUCKET)
            with self._lock:
                if outcome is None:
                    self.failed += 1
                    self.err_at[bucket][shard] += 1
                    self.errors[shard][error] += 1
                else:
                    self.acked[key].append(item)
                    self.ok_at[bucket][shard] += 1
                    if outcome:
                        self.confirmed[key].append(item)
            if self.observe:
                kind = "failed" if outcome is None else "confirmed" if outcome else "acknowledged"
                self.observe(shard, kind)
            if outcome is None:
                self.map.refresh()
            time.sleep(self.pause)
        for conn in conns.values():
            conn.close()

    def _send(self, conns, shard: str, slot: int, key: str,
              item: str) -> tuple[bool | None, str]:  # fmt: skip
        """(None, why): failed; (False, ""): acknowledged only; (True, ""): confirmed too."""
        asking = None  # the node an ASK named, for the next attempt only
        for _ in range(3):  # two redirects at most (an ASK, then a MOVED)
            addr = asking or self.map.owner(slot)
            if addr is None:
                return None, "no owner in the slot map"
            try:
                conn = conns.get(addr) or conns.setdefault(addr, _connect(addr))
                if asking:  # ASKING lets the next command through, on this connection only
                    pipe = conn.pipeline(transaction=False)
                    pipe.execute_command("ASKING")
                    pipe.rpush(key, item)
                    pipe.execute()
                else:
                    conn.rpush(key, item)
                if not self.wait:
                    return False, ""
                return conn.execute_command("WAIT", 1, self.wait_ms) >= 1, ""
            except MovedError as moved:  # before AskError: MovedError is a subclass of it
                self._redirect(shard, "moved")
                self.map.moved(moved.slot_id, f"{moved.host}:{moved.port}")
                asking = None
            except AskError as ask:
                self._redirect(shard, "ask")
                asking = f"{ask.host}:{ask.port}"
            except TryAgainError:
                self._redirect(shard, "tryagain")
                asking = None
                time.sleep(0.01)
            except redis.RedisError as error:
                if conn := conns.pop(addr, None):
                    conn.close()
                return None, _kind(error)
        return None, "redirected three times"

    def _redirect(self, shard: str, kind: str) -> None:
        with self._lock:
            self.redirects[shard][kind] += 1
        if self.redirected:
            self.redirected(shard, kind)

    def report(self) -> Report:
        """Read every list back (from the current owners) and count what is gone."""
        self.map.refresh(force=True)
        lost, lost_confirmed = dict.fromkeys(SHARDS, 0), 0
        for key in self.keys:
            host, port = self.map.owner(key_slot(key.encode())).rsplit(":", 1)
            present = set(redis.Redis(host, int(port), decode_responses=True).lrange(key, 0, -1))
            lost[shard_of(key_slot(key.encode()))] += sum(i not in present for i in self.acked[key])
            lost_confirmed += sum(i not in present for i in self.confirmed[key])
        buckets = sorted(set(self.ok_at) | set(self.err_at))
        timeline = [{"t": round(b * BUCKET, 1), "ok": dict(self.ok_at[b]),
                     "err": dict(self.err_at[b])} for b in buckets]  # fmt: skip
        return Report(
            acknowledged=sum(map(len, self.acked.values())),
            confirmed={s: sum(len(self.confirmed[k]) for k in self.shard_keys[s]) for s in SHARDS},
            failed=self.failed,
            lost=lost,
            lost_confirmed=lost_confirmed,
            errors={shard: dict(kinds) for shard, kinds in self.errors.items()},
            redirects={shard: dict(kinds) for shard, kinds in self.redirects.items()},
            timeline=timeline,
        )
