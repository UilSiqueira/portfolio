"""The "traffic storm": steady load on the cluster while a visitor breaks it, then a
scoreboard of what held.

A run sends, for `seconds` (capped):

- **reads** of a product catalog, the way an API serves them: the user's rate limit first
  (`ratelimit.py`), then the cache (`cache.py`) in front of a slow Postgres. Popular
  products are read far more than the rest (Zipf), so the cache matters.
  When Redis does not answer, the reader goes to the database instead, and skips that
  shard for a second (`ShardBreaker`): the moment a cache outage becomes a database
  outage. A **bulkhead** stands in between: at most
  `DB_CAP` database reads at once, and a read that finds it full is refused at once
  ("shed") instead of queueing. The rate limiter **fails open**: without Redis it lets
  requests through (counted), since refusing everyone would be the bigger outage.
- **writes** (`traffic.py`): unique ids appended on every shard, each acknowledged by the
  primary and, with `wait`, confirmed by `WAIT 1` when a replica has it.

Whoever starts a run gets a token that lets them kill a shard's primary, cut it off the
cluster bus, take an AZ down, heal, move slots from B to C under the load (`reshard.py`,
legacy or atomic), or stop the run; the faults go through `faults.py`, the one service
with the Docker socket. Anyone else can watch.

At the end the faults are undone, the cluster settles (a node that was cut off rejoins as
a replica and drops what it took alone), the writes are read back and counted, and the
slots and each primary go back where the placement plan puts them (`chaos.rebalance`).
The scoreboard checks what must hold whatever was broken: no confirmed write lost (and,
when only slots moved, no write lost at all), the database never above its cap, no read
failed with an error, every node back and the layout as planned.
Then, with a Prometheus URL, the run is recorded for the replay mode (`recording.py`).
"""

import bisect
import itertools
import json
import logging
import random
import re
import secrets
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx
import redis
from redis.crc import key_slot
from redis.exceptions import RedisClusterException

from rcluster import DATABASE, NODES, bootstrap, chaos, client, metrics, recording, reshard
from rcluster.cache import Cache
from rcluster.catalog import Catalog
from rcluster.faults import Refused
from rcluster.placement import plan
from rcluster.ratelimit import RateLimiter, Window
from rcluster.topology import read
from rcluster.traffic import RANGES, SHARDS, Traffic, shard_of

MAX_SECONDS = 120
PRODUCTS = 1_000
READERS = 8
READ_PAUSE = 0.005  # seconds between one reader's reads
DB_CAP = 4  # the bulkhead: database reads at once
DB_DELAY = 0.02  # seconds each database read takes (a heavy query)
SKIP_FOR = 1.0  # seconds a reader skips Redis for a shard that just failed (the breaker)
CACHE_TTL = 5.0  # short, so entries keep expiring and loading during a run
# Zipf (s = 1): product k is read in proportion to 1/k; product 1 gets about 13% of reads.
# Products 1 and 2 hash to shard B, so B serves about half the reads (hot keys).
POPULARITY = list(itertools.accumulate(1 / k for k in range(1, PRODUCTS + 1)))
USERS = 40
NOISY = 0.15  # the share of reads from one user who goes over the limit
# The noisy user goes over 20 a second; the others read about 11 a second each, under both
# limits for a whole run (at 600 a minute they would all be refused from about 50 s on).
LIMITS = (Window("second", 20, 1_000), Window("minute", 1_200, 60_000))
SERIES_CACHE = 1.5  # seconds: every watcher of a live run shares one set of queries
# The reshard action: B serves about half the reads (hot keys); move its top 1,000 slots,
# product 2's among them, to C's primary.
RESHARD_SLOTS = (RANGES[1][1] - 999, RANGES[1][1])
FAULTS = ("kill-primary", "partition-primary", "zone-down")
SHARD = re.compile(r"[ABC]")
ZONE = re.compile(r"az-[a-z]")
REDIS_ERRORS = (redis.RedisError, RedisClusterException)
log = logging.getLogger(__name__)


class Busy(Exception):
    """Another run is in progress, or the cluster is not ready for one."""


class Forbidden(Exception):
    """The token does not belong to the current run."""


class Shed(Exception):
    """The bulkhead is full."""


class Bulkhead:
    """At most `cap` callers inside at once; the next one is refused, not queued."""

    def __init__(self, cap: int) -> None:
        self.cap = cap
        self._slots = threading.BoundedSemaphore(cap)

    @contextmanager
    def enter(self):
        if not self._slots.acquire(blocking=False):
            raise Shed()
        try:
            yield
        finally:
            self._slots.release()


class ShardBreaker:
    """Skip Redis for a shard that just failed; once every `cool` seconds, let one request
    try it again (half-open), and close when one gets through.

    Without it, every read of a dead shard waits out the client's timeouts (about a
    second) before it falls back: the timeouts throttle the readers, by accident, and each
    failure makes the cluster client reread its slot map, which slows the other shards
    too. A client in production stops asking a node that does not answer; then the
    database takes the whole read rate of that shard, and needs a bulkhead of its own."""

    def __init__(self, cool: float = SKIP_FOR) -> None:
        self.cool, self._lock = cool, threading.Lock()
        self._open = dict.fromkeys(SHARDS, False)
        self._retry_at = dict.fromkeys(SHARDS, 0.0)

    def allow(self, shard: str) -> bool:
        with self._lock:
            if not self._open[shard]:
                return True
            if time.monotonic() >= self._retry_at[shard]:  # this caller is the probe
                self._retry_at[shard] = time.monotonic() + self.cool
                return True
            return False

    def success(self, shard: str) -> None:
        if self._open[shard]:
            with self._lock:
                self._open[shard] = False

    def trip(self, shard: str) -> None:
        with self._lock:
            self._open[shard] = True
            self._retry_at[shard] = time.monotonic() + self.cool


class HttpFaults:
    """The faults service over HTTP (in compose); `faults.Faults` has the same methods."""

    def __init__(self, url: str) -> None:
        self.url, self.http = url, httpx.Client(timeout=15)

    def _call(self, method: str, path: str) -> dict:
        answer = self.http.request(method, f"{self.url}{path}")
        if answer.status_code == 409:
            raise Refused(answer.json().get("error", "refused"))
        answer.raise_for_status()
        return answer.json()

    def nodes(self) -> dict:
        return self._call("GET", "/nodes")

    def kill(self, node: str) -> dict:
        return self._call("POST", f"/nodes/{node}/kill")

    def isolate(self, node: str) -> dict:
        return self._call("POST", f"/nodes/{node}/isolate")

    def zone_down(self, az: str) -> dict:
        return self._call("POST", f"/zones/{az}/down")

    def restore(self) -> dict:
        return self._call("POST", "/restore")


@dataclass
class Run:
    run_id: str
    token: str
    seconds: float
    wait: bool
    placement: str
    started_at: float
    state: str = "preparing"  # re-forming the cluster if needed; "running", "restoring", "done"
    stopped: bool = False
    ended_at: float | None = None
    reads: Counter = field(default_factory=Counter)
    writes: Counter = field(default_factory=Counter)  # outcome -> count
    redirects: Counter = field(default_factory=Counter)  # the writers': moved, ask, tryagain
    reshards: list[dict] = field(default_factory=list)  # moves done (reshard.Moved)
    limiter: Counter = field(default_factory=Counter)
    db_peak: int = 0
    db_reads_before: int = 0  # the catalog's counter at the start (it lives across runs)
    events: list[dict] = field(default_factory=list)
    scoreboard: dict | None = None
    recording: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def event(self, kind: str, **details) -> None:
        with self.lock:
            self.events.append({"t": round(time.time() - self.started_at, 1), "kind": kind,
                                **details})  # fmt: skip

    def public(self) -> dict:
        with self.lock:
            return {"run_id": self.run_id, "state": self.state, "seconds": self.seconds,
                    "wait": self.wait, "placement": self.placement,
                    "started_at": self.started_at, "ended_at": self.ended_at,
                    "stopped": self.stopped, "reads": dict(self.reads),
                    "writes": dict(self.writes), "limiter": dict(self.limiter),
                    "redirects": dict(self.redirects), "reshards": list(self.reshards),
                    "db": {"peak": self.db_peak, "cap": DB_CAP},
                    "events": list(self.events), "scoreboard": self.scoreboard,
                    "recording": self.recording}  # fmt: skip


class Storm:
    def __init__(self, faults=None, database: str = DATABASE, nodes=NODES,
                 prometheus_url: str | None = None, recordings: Path | None = None,
                 db_cap: int = DB_CAP) -> None:  # fmt: skip
        self.faults, self.database, self.nodes = faults, database, nodes
        self.prometheus_url, self.recordings = prometheus_url, recordings
        self.bulkhead = Bulkhead(db_cap)
        self.breaker = ShardBreaker()
        self.run: Run | None = None
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._catalog: Catalog | None = None  # made on the first run
        self._db_now = 0
        self._db_lock = threading.Lock()
        self._local = threading.local()
        self._series: tuple[float, str, dict] | None = None
        self._series_lock = threading.Lock()
        self._nodes_seen: tuple[float, dict] | None = None
        self._reshard: threading.Thread | None = None
        self.http = httpx.Client(timeout=10)
        metrics.DB_CAP.set(db_cap)

    # What the API calls.

    def start(self, seconds: float = 60, wait: bool = True, placement: str = "right") -> Run:
        """A run on the cluster laid out by `placement` ("right": every replica in another AZ
        than its primary; "wrong": in the same one). If the cluster has the other layout,
        the run re-forms it first (an empty cluster, about 10 s)."""
        if not 5 <= seconds <= MAX_SECONDS:
            raise ValueError(f"seconds: 5 to {MAX_SECONDS}")
        if placement not in ("right", "wrong"):
            raise ValueError("placement: right or wrong")
        with self._lock:
            if self.run is not None and self.run.state != "done":
                raise Busy(f"run {self.run.run_id} in progress")
            if self.faults and any(n["state"] != "up" for n in self.faults.nodes().values()):
                raise Busy("a node is not up: wait for the faults to be undone")
            if self._catalog is None:
                self._catalog = Catalog(self.database, delay=DB_DELAY,
                                        size=self.bulkhead.cap * 2)  # fmt: skip
                self._catalog.seed(PRODUCTS)
            run = Run(uuid.uuid4().hex[:8], secrets.token_urlsafe(16), seconds, wait,
                      placement, time.time())  # fmt: skip
            self.run = run
            self._series = None
        threading.Thread(target=self._drive, args=(run,), name=f"storm-{run.run_id}",
                         daemon=True).start()  # fmt: skip
        return run

    def status(self) -> dict | None:
        run = self.run
        if run is None:
            return None
        return run.public() | {"nodes": self.node_states(), "primaries": self.primaries()}

    def act(self, token: str, action: str, shard: str | None = None, az: str | None = None,
            method: str | None = None) -> dict:  # fmt: skip
        """kill-primary / partition-primary (of `shard`), zone-down (`az`), heal, reshard
        (`method`), stop."""
        run = self._owner(token)
        if action == "stop":
            run.stopped = True
            return run.public()
        if action == "reshard":
            return self._start_reshard(run, method)
        if action in FAULTS and self._resharding():
            raise Refused("slots are moving: wait for the move to end")
        if not self.faults:
            raise ValueError("no faults service")
        if action in ("kill-primary", "partition-primary"):
            if not shard or not SHARD.fullmatch(shard):
                raise ValueError("shard: A, B or C")
            node = self.primaries().get(shard)
            if node is None:
                raise Refused(f"shard {shard} has no primary now")
            nodes = (self.faults.kill if action == "kill-primary" else self.faults.isolate)(node)
            run.event(action, shard=shard, node=node)
        elif action == "zone-down":
            if not az or not ZONE.fullmatch(az):
                raise ValueError("az: az-a, az-b or az-c")
            nodes = self.faults.zone_down(az)
            run.event(action, az=az)
        elif action == "heal":
            nodes = self.faults.restore()
            run.event("heal", by="visitor")
        else:
            raise ValueError("action: kill-primary, partition-primary, zone-down, heal, "
                             "reshard, stop")  # fmt: skip
        self._nodes_seen = (time.monotonic(), nodes)
        return nodes

    def node_states(self) -> dict | None:
        """Each node's state from the faults service ("up", "down", "isolated"), cached."""
        if not self.faults:
            return None
        seen = self._nodes_seen
        if seen and time.monotonic() - seen[0] < SERIES_CACHE:
            return seen[1]
        try:
            nodes = self.faults.nodes()
        except (httpx.HTTPError, RuntimeError, OSError):
            return seen[1] if seen else None
        self._nodes_seen = (time.monotonic(), nodes)
        return nodes

    def primaries(self) -> dict[str, str]:
        """Shard -> the node (a1..c2) serving its slots now, as the reachable nodes see it."""
        names = {n["addr"]: name for name, n in (self.node_states() or {}).items()}
        try:
            nodes = read(self.nodes, zones=False, timeout=0.5)
        except (ConnectionError, redis.RedisError):
            return {}
        found = {}
        for shard, (first, _) in zip(SHARDS, RANGES, strict=True):
            owners = [n.addr for n in nodes if n.serving
                      and any(a <= first <= b for a, b in n.slots)]  # fmt: skip
            if owners:
                found[shard] = names.get(owners[-1], owners[-1])
        return found

    def series(self) -> dict | None:
        """The current run so far, in a recording's format, so the page draws a live run
        and a replay with the same code. None without a run or without Prometheus."""
        run = self.run
        if run is None or not self.prometheus_url:
            return None
        with self._series_lock:
            if self._series and self._series[1] == run.run_id \
                    and time.monotonic() - self._series[0] < SERIES_CACHE:  # fmt: skip
                return self._series[2]
            end = run.ended_at + 3 if run.ended_at else time.time()
            data = recording.record(self.prometheus_url, run.started_at, end, client=self.http)
            data |= {"run": run.public(), "nodes": self.topology()}
            self._series = (time.monotonic(), run.run_id, data)
            return data

    def latest(self) -> Path | None:
        """The newest recording of a run whose scoreboard passed: what replay mode plays."""
        if not self.recordings or not self.recordings.is_dir():
            return None
        newest = sorted(self.recordings.glob("run-*.json"), key=lambda p: p.stat().st_mtime)
        for path in reversed(newest):
            try:
                board = json.loads(path.read_text())["run"]["scoreboard"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if board and board.get("passed"):
                return path
        return None

    def wait_done(self, timeout: float) -> Run:
        deadline = time.monotonic() + timeout
        while (run := self.run) is not None and run.state != "done":
            if time.monotonic() > deadline:
                raise TimeoutError(f"run {run.run_id} still {run.state}")
            time.sleep(0.2)
        return run

    def close(self) -> None:
        """Ends a run in progress (without its recording), then the connections."""
        self._closing.set()
        try:
            self.wait_done(timeout=120)
        except TimeoutError:
            log.warning("closing with a run still in progress")
        if self._catalog:
            self._catalog.close()

    def topology(self) -> dict:
        """Each node's name and AZ by address, for the page ({} without the faults service)."""
        return {n["addr"]: {"name": name, "az": n["az"]}
                for name, n in (self.node_states() or {}).items()}  # fmt: skip

    def _resharding(self) -> bool:
        return self._reshard is not None and self._reshard.is_alive()

    def _start_reshard(self, run: Run, method: str | None) -> dict:
        """Move `RESHARD_SLOTS` from B's primary to C's, in a thread; once per run, with
        every node up (a failover in the middle of a legacy move strands its slots)."""
        if method not in reshard.METHODS:
            raise ValueError(f"method: {' or '.join(reshard.METHODS)}")
        first, last = RESHARD_SLOTS
        with self._lock:
            if self._resharding() or any(e["kind"] == "reshard" for e in run.events):
                raise Refused("the slots move once per run")
            if any(n["state"] != "up" for n in (self.node_states() or {}).values()):
                raise Refused("a node is down or cut off: heal first")
            source, target = reshard.owner_of(first), reshard.owner_of(RANGES[2][0])
            name = {addr: n["name"] for addr, n in self.topology().items()}
            run.event("reshard", method=method, first=first, last=last,
                      source=name.get(source, source), target=name.get(target, target))  # fmt: skip
            self._reshard = threading.Thread(target=self._move, daemon=True,
                                             args=(run, method, source, target))  # fmt: skip
            self._reshard.start()
        return {"method": method, "first": first, "last": last}

    def _move(self, run: Run, method: str, source: str, target: str) -> None:
        first, last = RESHARD_SLOTS
        try:
            moved = reshard.move(method, source, target, first, last)
        except Exception as error:
            log.exception("reshard %s", method)
            run.event("reshard_failed", method=method, error=str(error)[:200])
            return
        run.event("reshard_done", method=method, keys=moved.keys,
                  seconds=round(moved.seconds, 2))  # fmt: skip
        with run.lock:
            run.reshards.append(asdict(moved))

    def _sample_slots(self) -> None:
        """How many slots each primary serves, for the page (`rcluster_slots`)."""
        try:
            nodes = read(self.nodes, zones=False, timeout=0.5)
        except (ConnectionError, redis.RedisError):
            return
        for n in nodes:
            metrics.SLOTS.labels(n.addr).set(sum(b - a + 1 for a, b in n.slots) if n.serving else 0)

    def _owner(self, token: str) -> Run:
        run = self.run
        if run is None or run.state != "running" or not secrets.compare_digest(token, run.token):
            raise Forbidden()
        return run

    # The run itself, in its own thread.

    def _drive(self, run: Run) -> None:
        catalog, rc, traffic = self._catalog, None, None
        try:
            if chaos.layout() != run.placement:
                started = time.monotonic()
                bootstrap.reset()
                bootstrap.form(plan(bootstrap.seats(), run.placement))
                run.event("formed", placement=run.placement,
                          seconds=round(time.monotonic() - started, 1))  # fmt: skip
            # A client per run: after a re-form its node ids would all be stale.
            rc = client.cluster(self.nodes, retries=1, timeout=0.5)
            limiter = RateLimiter(rc, LIMITS, prefix="storm:rl")
            cache = Cache(rc, self._load, prefix="storm", ttl=CACHE_TTL)
            run.state = "running"
            metrics.RUNNING.set(1)
            metrics.DB_IN_FLIGHT_PEAK.set(0)
            run.db_reads_before = catalog.reads
            run.event("run_started", seconds=run.seconds, wait=run.wait)

            def observe(shard: str, outcome: str) -> None:
                metrics.WRITES.labels(shard, outcome).inc()
                with run.lock:
                    run.writes[outcome] += 1

            def redirected(shard: str, kind: str) -> None:
                metrics.REDIRECTS.labels(kind).inc()
                with run.lock:
                    run.redirects[kind] += 1

            # 30 keys a shard, so some of them live in the slots the reshard moves.
            traffic = Traffic(f"storm:{run.run_id}:", wait=run.wait, pause=0.01,
                              keys_per_shard=30, observe=observe,
                              redirected=redirected)  # fmt: skip
            readers = [threading.Thread(target=self._reader, args=(run, cache, limiter, n),
                                        daemon=True) for n in range(READERS)]  # fmt: skip
            with traffic:
                for reader in readers:
                    reader.start()
                end, sampled = time.monotonic() + run.seconds, 0.0
                while time.monotonic() < end and not run.stopped and not self._closing.is_set():
                    if time.monotonic() - sampled >= 1:
                        sampled = time.monotonic()
                        self._sample_slots()
                    time.sleep(0.2)
                if self._reshard is not None:
                    self._reshard.join()  # a move is not cut short: it ends, then all goes back
                run.state = "restoring"
                run.event("load_ended", stopped=run.stopped)
                for reader in readers:
                    reader.join(timeout=10)
            run.scoreboard = self._finish(run, traffic, cache, catalog)
            run.ended_at = time.time()
            run.event("run_ended", passed=run.scoreboard["passed"])
            if self.prometheus_url and self.recordings and not self._closing.is_set():
                time.sleep(3)  # one more scrape, so the recording has the end
                data = recording.record(self.prometheus_url, run.started_at, run.ended_at + 3)
                data |= {"run": run.public() | {"state": "done"}, "nodes": self.topology()}
                run.recording = str(recording.save(self.recordings, run.run_id, data))
        except Exception:
            log.exception("run %s failed", run.run_id)
            run.ended_at = run.ended_at or time.time()
        finally:
            metrics.RUNNING.set(0)
            if traffic is not None:
                self._forget(rc, traffic)
            if rc is not None:
                rc.close()
            run.state = "done"

    def _finish(self, run: Run, traffic: Traffic, cache: Cache, catalog: Catalog) -> dict:
        """Undo the faults, count what the writes lost, put the primaries back; score."""
        if self.faults:
            self.faults.restore()
        chaos.settle(timeout=90)
        report = traffic.report()  # after the settle: a cut-off primary has rejoined
        rebalanced = chaos.rebalance(run.placement, timeout=90)
        self._sample_slots()
        run.event("restored", how=rebalanced)
        nodes = self.node_states() if self.faults else None
        lookups = cache.stats.hits + cache.stats.misses
        board = {
            "writes": {"acknowledged": report.acknowledged,
                       "confirmed": sum(report.confirmed.values()), "failed": report.failed,
                       "lost": report.lost, "lost_confirmed": report.lost_confirmed},
            "outage_seconds": {s: report.outage(s) for s in SHARDS},
            "errors": report.errors,
            "reads": dict(run.reads),
            "hit_ratio": round(cache.stats.hits / lookups, 3) if lookups else None,
            "database": {"reads": catalog.reads - run.db_reads_before,
                         "peak_in_flight": run.db_peak, "cap": DB_CAP},
            "limiter": dict(run.limiter),
            "redirects": report.redirects,
            "reshards": list(run.reshards),
            "rebalanced": rebalanced,
        }  # fmt: skip
        checks = {  # DB_CAP is the promise; the bulkhead (`db_cap`) is what keeps it
            f"the database never had more than {DB_CAP} reads at once": run.db_peak <= DB_CAP,
            "no read failed with an error": run.reads["error"] == 0,
            "every node back": nodes is None or all(n["state"] == "up" for n in nodes.values()),
            f"each primary where the {run.placement} placement puts it":
                rebalanced != "reset" and chaos.layout() == run.placement,
        }  # fmt: skip
        if run.reshards and not any(e["kind"] in FAULTS for e in run.events):
            # Only slots moved, no node failed: then not even an unconfirmed write may go.
            checks = {"no write lost while the slots moved": not any(report.lost.values())} \
                | checks  # fmt: skip
        if run.wait:
            checks = {"no confirmed write lost": report.lost_confirmed == 0} | checks
        board["checks"] = checks
        board["passed"] = all(checks.values())
        return board

    def _forget(self, rc, traffic: Traffic) -> None:
        """The write lists have no TTL (eviction never takes them): delete them."""
        try:
            for key in traffic.keys:
                rc.delete(key)
        except REDIS_ERRORS:
            log.warning("could not delete the run's write lists")

    def _reader(self, run: Run, cache: Cache, limiter: RateLimiter, n: int) -> None:
        rng = random.Random(f"{run.run_id}-{n}")
        while run.state == "running" and not run.stopped and not self._closing.is_set():
            user = "noisy" if rng.random() < NOISY else f"u{rng.randrange(USERS)}"
            item = bisect.bisect(POPULARITY, rng.random() * POPULARITY[-1]) + 1
            began = time.perf_counter()
            outcome = self._read(run, cache, limiter, user, item)
            metrics.READ_SECONDS.observe(time.perf_counter() - began)
            metrics.READS.labels(outcome).inc()
            with run.lock:
                run.reads[outcome] += 1
            time.sleep(READ_PAUSE)

    def _read(self, run: Run, cache: Cache, limiter: RateLimiter, user: str, item: int) -> str:
        """cache, database, fallback, shed, limited or error."""
        limit = "fail_open"  # without Redis, let it through: refusing all is worse
        shard = _shard(limiter.keys(user)[0])
        if self.breaker.allow(shard):
            try:
                limit = "allowed" if limiter.hit(user).allowed else "limited"
                self.breaker.success(shard)
            except REDIS_ERRORS:
                self.breaker.trip(shard)
        metrics.LIMITER.labels(limit).inc()
        with run.lock:
            run.limiter[limit] += 1
        if limit == "limited":
            return "limited"
        self._local.loaded = False
        shard = _shard(cache.key(item))
        try:
            if self.breaker.allow(shard):
                cache.get(item)
                self.breaker.success(shard)
                return "database" if self._local.loaded else "cache"
        except Shed:
            return "shed"
        except REDIS_ERRORS:
            self.breaker.trip(shard)
            if self._local.loaded:  # loaded, then could not store it: answered anyway
                return "database"
        except Exception:
            log.exception("read %s", item)
            return "error"
        try:
            self._load(item, run)  # Redis did not answer: the database, through the bulkhead
            return "fallback"
        except Shed:
            return "shed"
        except Exception:
            log.exception("fallback read %s", item)
            return "error"

    def _load(self, item: int, run: Run | None = None) -> dict | None:
        """A database read, through the bulkhead (raises Shed when it is full)."""
        catalog = self._catalog
        run = run or self.run
        with self.bulkhead.enter():
            self._local.loaded = True
            with self._db_lock:  # counted at the database, not at the bulkhead: what it bears
                self._db_now += 1
                if run and self._db_now > run.db_peak:
                    run.db_peak = self._db_now
                    metrics.DB_IN_FLIGHT_PEAK.set(self._db_now)
                metrics.DB_IN_FLIGHT.set(self._db_now)
            try:
                metrics.DB_READS.inc()
                return catalog.get(item)
            finally:
                with self._db_lock:
                    self._db_now -= 1
                    metrics.DB_IN_FLIGHT.set(self._db_now)


def _shard(key: str) -> str:
    return shard_of(key_slot(key.encode()))
