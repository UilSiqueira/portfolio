"""The "Black Friday" load controller: one run at a time, then an integrity scoreboard.

A run sends `orders` orders over `seconds` (capped), through the same `create_order` the
API uses, with one declined card every `decline_every` orders. Whoever starts it gets a
token that lets them scale the consumers, kill one, or stop the run; anyone else can
watch its status. When every order has settled (or `DRAIN_LIMIT` passes) the scoreboard
checks what must hold whatever happened during the run: no order charged twice, nothing
refunded, Stripe and we agree on what was charged, declined cards charged nothing, stock
matches what was sold, one invoice and one label per order that got them. Then, if a
Prometheus URL is set, the run is recorded for the replay mode (`recording.py`).
"""

import json
import logging
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import psycopg

from payments import metrics, recording, store
from payments.saga import Status
from payments.store import Item, OrderRequest

MAX_ORDERS = 3_000  # about 10 orders/s drain on the demo machine: a run ends within minutes
MAX_SECONDS = 120
DRAIN_LIMIT = 600.0  # seconds after the last order; then the run ends as timed out
SKU = "SKU-BF"
CARD, DECLINED = "pm_card_visa", "pm_card_visa_chargeDeclined"
WRITERS = 4  # connections creating orders in parallel
SERIES_CACHE = 1.5  # seconds: every watcher of a live run shares one set of queries
ZONE = re.compile(r"az-[a-z]")  # goes into the zones service's URL: nothing else
log = logging.getLogger(__name__)


class Busy(Exception):
    """Another run is in progress."""


class Forbidden(Exception):
    """The token does not belong to the current run."""


@dataclass
class Run:
    run_id: str
    token: str
    orders: int
    seconds: float
    decline_every: int
    started_at: float
    state: str = "generating"  # then "draining", "done"
    sent: int = 0
    stopped: bool = False
    timed_out: bool = False
    ended_at: float | None = None
    scoreboard: dict | None = None
    recording: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def customer(self) -> str:
        return f"bf_{self.run_id}"  # synthetic, marks the run's orders

    def public(self) -> dict:
        return {"run_id": self.run_id, "state": self.state, "orders": self.orders,
                "seconds": self.seconds, "sent": self.sent, "stopped": self.stopped,
                "timed_out": self.timed_out, "started_at": self.started_at,
                "ended_at": self.ended_at, "scoreboard": self.scoreboard,
                "recording": self.recording}  # fmt: skip


class LoadController:
    def __init__(self, database: str, runtime, sims_url: str | None = None,
                 prometheus_url: str | None = None, recordings: Path | None = None,
                 drain_limit: float = DRAIN_LIMIT,
                 zones_url: str | None = None) -> None:  # fmt: skip
        self.database, self.runtime = database, runtime
        self.sims_url, self.prometheus_url = sims_url, prometheus_url
        self.recordings, self.drain_limit = recordings, drain_limit
        self.run: Run | None = None
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._series: tuple[float, str, dict] | None = None  # (when, run id, data)
        self._series_lock = threading.Lock()
        self._http = httpx.Client(timeout=10)
        self.zones_url = zones_url  # the zones service (`zones.py`): the "take down an AZ" button
        self._zones: tuple[float, dict | None] | None = None  # (when, az -> state)
        self._zones_lock = threading.Lock()

    # What the API calls.

    def start(self, orders: int, seconds: float, decline_every: int = 50) -> Run:
        if not 1 <= orders <= MAX_ORDERS:
            raise ValueError(f"orders: 1 to {MAX_ORDERS}")
        if not 1 <= seconds <= MAX_SECONDS:
            raise ValueError(f"seconds: 1 to {MAX_SECONDS}")
        if decline_every < 0:
            raise ValueError("decline_every: 0 (none) or more")
        with self._lock:
            if self.run is not None and self.run.state != "done":
                raise Busy(self.run.run_id)
            run = Run(uuid.uuid4().hex[:8], secrets.token_urlsafe(16), orders, seconds,
                      decline_every, time.time())  # fmt: skip
            self.run = run
        threading.Thread(target=self._drive, args=(run,), name=f"run-{run.run_id}",
                         daemon=True).start()  # fmt: skip
        return run

    def status(self) -> dict | None:
        run = self.run
        if run is None:
            return None
        events = [e for e in list(self.runtime.events) if e["at"] >= run.started_at]
        return run.public() | {"consumers": self.runtime.pool(), "events": events,
                               "zones": self.zones()}  # fmt: skip

    def zones(self) -> dict | None:
        """Each AZ's broker: "up", "starting" or "down" (None without the zones service)."""
        if not self.zones_url:
            return None
        with self._zones_lock:
            if self._zones and time.monotonic() - self._zones[0] < SERIES_CACHE:
                return self._zones[1]
            try:
                found = self._http.get(f"{self.zones_url}/zones").json()
            except (httpx.HTTPError, ValueError):
                found = None
            self._zones_seen(found, by="timer")  # back without us: the zones service's timer
            return found

    def zone(self, token: str, az: str, action: str) -> dict:
        """Take an AZ's broker down, or bring it back, for the run's owner."""
        run = self._owner(token)
        if action not in ("down", "up") or not ZONE.fullmatch(az) or not self.zones_url:
            raise ValueError("zones: az-a, az-b or az-c; down or up; with the zones service")
        return self._zone(run, az, action, by="visitor")

    def _zone(self, run: Run, az: str, action: str, by: str) -> dict:
        with self._zones_lock:
            answer = self._http.post(f"{self.zones_url}/zones/{az}/{action}")
            if answer.status_code == 409:
                raise ValueError(answer.json().get("error", "refused"))
            answer.raise_for_status()
            self._zones = (time.monotonic(), answer.json())
            self.runtime._event(f"zone_{action}", zone=az, run=run.run_id, by=by)
            return answer.json()

    def _zones_seen(self, found: dict | None, by: str) -> None:
        """Note a zone that came back since the last look, as an event of the run."""
        before = self._zones[1] if self._zones else None
        self._zones = (time.monotonic(), found)
        run = self.run
        if before and found and run and run.state != "done":
            for az, now in found.items():
                if before.get(az) == "down" and now != "down":
                    self.runtime._event("zone_up", zone=az, run=run.run_id, by=by)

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
            data = recording.record(self.prometheus_url, run.started_at, end, client=self._http)
            data |= {"run": run.public(), "events": self.status()["events"]}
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

    def scale(self, token: str, count: int) -> dict:
        self._owner(token)
        return self.runtime.scale(count)

    def kill(self, token: str, group: str = "payment") -> str:
        self._owner(token)
        return self.runtime.kill(group)

    def stop(self, token: str) -> None:
        self._owner(token).stopped = True

    def close(self) -> None:
        self._closing.set()

    def _owner(self, token: str) -> Run:
        run = self.run
        if run is None or run.state == "done" or not secrets.compare_digest(token, run.token):
            raise Forbidden()
        return run

    # The run itself, in its own thread.

    def _drive(self, run: Run) -> None:
        try:
            self.runtime.scale(1)  # every run starts from one consumer per service
            with psycopg.connect(self.database) as conn, conn.transaction():
                conn.execute(
                    "insert into inventory (sku, price_cents, available) values (%s, 9900, %s)"
                    " on conflict (sku) do update set available = excluded.available",
                    (SKU, run.orders),
                )
            before = self._sims()
            self.runtime._event("run_started", run=run.run_id, orders=run.orders,
                                seconds=run.seconds)  # fmt: skip
            self._generate(run)
            run.state = "draining"
            self.runtime._event("load_ended", run=run.run_id, sent=run.sent)
            deadline = time.monotonic() + self.drain_limit
            while self._in_flight(run) and not self._closing.is_set():
                if time.monotonic() > deadline:
                    run.timed_out = True
                    break
                self.zones()  # notices a zone the zones service brought back
                self._closing.wait(1.0)
            self._restore_zones(run)
            run.scoreboard = self._scoreboard(run, before, self._sims())
            run.ended_at = time.time()
            self.runtime._event("run_ended", run=run.run_id, passed=run.scoreboard["passed"])
            if self.prometheus_url and self.recordings and not self._closing.is_set():
                time.sleep(3)  # one more scrape, so the recording has the end
                data = recording.record(self.prometheus_url, run.started_at, run.ended_at + 3)
                data |= {"run": run.public() | {"state": "done"}, "events": self.status()["events"]}
                run.recording = str(recording.save(self.recordings, run.run_id, data))
        except Exception:
            log.exception("run %s failed", run.run_id)
            run.ended_at = run.ended_at or time.time()
        finally:
            run.state = "done"

    def _generate(self, run: Run) -> None:
        rate = run.orders / run.seconds
        started = time.monotonic()

        def write(first: int) -> None:
            with psycopg.connect(self.database) as conn:
                for n in range(first, run.orders, WRITERS):
                    if run.stopped or self._closing.is_set():
                        return
                    if (wait := started + n / rate - time.monotonic()) > 0:
                        time.sleep(wait)
                    declined = run.decline_every and n % run.decline_every == run.decline_every - 1
                    request = OrderRequest(run.customer, (Item(SKU, 1),),
                                           DECLINED if declined else CARD)  # fmt: skip
                    store.create_order(conn, f"run:{run.run_id}:{n}", request)
                    metrics.ORDERS.labels("false").inc()
                    with run.lock:
                        run.sent += 1

        writers = [threading.Thread(target=write, args=(i,), daemon=True) for i in range(WRITERS)]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join()

    def _restore_zones(self, run: Run) -> None:
        """A run never ends with a zone down (the zones service also restores on a timer)."""
        for az, state in (self.zones() or {}).items():
            if state == "down":
                try:
                    self._zone(run, az, "up", by="run")
                except (httpx.HTTPError, ValueError):
                    log.exception("could not bring zone %s back", az)

    def _in_flight(self, run: Run) -> int:
        with psycopg.connect(self.database) as conn:
            return conn.execute(
                "select count(*) from orders o join sagas s using (order_id)"
                " where o.customer_ref = %s and s.state->>'status' not in (%s, %s, %s)",
                (run.customer, Status.COMPLETED, Status.CANCELLED, Status.NEEDS_ATTENTION),
            ).fetchone()[0]

    def _sims(self) -> dict | None:
        if not self.sims_url:
            return None
        try:
            return httpx.get(f"{self.sims_url}/_sim/stats", timeout=5).json()
        except httpx.HTTPError:
            log.warning("simulators unreachable: the scoreboard skips their checks")
            return None

    def _scoreboard(self, run: Run, before: dict | None, after: dict | None) -> dict:
        with psycopg.connect(self.database) as conn:
            one = lambda sql: conn.execute(sql, (run.customer,)).fetchone()[0]  # noqa: E731
            mine = "from orders o join {} using (order_id) where o.customer_ref = %s"
            statuses = dict(conn.execute(
                "select s.state->>'status', count(*) " + mine.format("sagas s") + " group by 1",
                (run.customer,),
            ).fetchall())  # fmt: skip
            charged = one("select count(*) " + mine.format("payments p")
                          + " and p.status = 'succeeded'")  # fmt: skip
            declined_charged = conn.execute(
                "select count(*) " + mine.format("payments p")
                + " and p.status = 'succeeded' and o.payment_method = %s",
                (run.customer, DECLINED),
            ).fetchone()[0]  # fmt: skip
            invoices = one("select count(invoice_key) " + mine.format("fulfillments f"))
            labels = one("select count(label_id) " + mine.format("fulfillments f"))
            sold = run.orders - conn.execute(
                "select available from inventory where sku = %s", (SKU,)
            ).fetchone()[0]  # fmt: skip
        count = {status.value: statuses.get(status.value, 0) for status in Status}
        settled = count["completed"] + count["cancelled"] + count["needs_attention"]
        holding = count["completed"] + count["needs_attention"]  # past the stock step for good
        board = {
            "orders": {"sent": run.sent, "settled": settled, **count},
            "charged": charged,
            "invoices": invoices,
            "labels": labels,
            "units_sold": sold,
        }
        checks = {
            "every order settled": settled == run.sent,
            "declined cards charged nothing": declined_charged == 0,
            "stock matches what was sold": sold == holding,
        }
        if before and after:
            delta = lambda part, key: after[part][key] - before[part][key]  # noqa: E731
            board["stripe"] = {
                key: delta("stripe", key)
                for key in ("captured_orders", "orders_charged_twice", "refunds",
                            "idempotent_replays")
            }  # fmt: skip
            checks |= {
                "no order charged twice": board["stripe"]["orders_charged_twice"] == 0,
                "nothing refunded": board["stripe"]["refunds"] == 0,
                "Stripe and we agree on what was charged":
                    board["stripe"]["captured_orders"] == charged,
                "one invoice per order that has one": delta("nfe", "invoices") == invoices,
                "one label per order that has one": delta("frete", "labels") == labels,
            }  # fmt: skip
        board["checks"] = checks
        board["passed"] = all(checks.values())
        return board
