"""stripe-sim's webhook sender: signed like Stripe, retried, and wrong on command.

The signature uses Stripe's scheme, `Stripe-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of
"<t>.<body>" with the endpoint secret>`, so the official SDK's `construct_event` verifies
it unchanged. Real Stripe retries a failed delivery for up to 3 days; the simulator retries
a few times within seconds.

Modes (`/_sim/webhooks`): `normal`; `duplicate` (every event sent twice); `reorder` (events
that arrive together are sent newest first).
"""

import hashlib
import hmac
import json
import queue
import threading
import time
from dataclasses import dataclass, field

import httpx

MODES = ("normal", "duplicate", "reorder")
BACKOFF = (0.2, 0.5, 1.0)  # seconds between delivery attempts
BATCH_WINDOW = 0.3  # seconds: events that arrive within it are delivered together


def sign(body: str, secret: str, timestamp: int | None = None) -> str:
    timestamp = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256)
    return f"t={timestamp},v1={mac.hexdigest()}"


@dataclass
class Delivery:
    event_id: str
    event_type: str
    status: int | None  # None: no answer (connection refused, timeout)


@dataclass
class WebhookSender:
    url: str | None  # set by configuration only, never through the control API
    secret: str
    mode: str = "normal"
    delivered: list[Delivery] = field(default_factory=list)
    _queue: queue.Queue = field(default_factory=queue.Queue)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        self.mode = mode

    def send(self, event: dict) -> None:
        if self.url:
            self._queue.put(event)

    def start(self) -> None:
        if self.url and self._thread is None:
            self._thread = threading.Thread(target=self._run, name="webhooks", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)

    def idle(self) -> bool:
        return self._queue.unfinished_tasks == 0

    def _run(self) -> None:
        with httpx.Client(timeout=5.0) as client:
            while not self._stop.is_set():
                try:
                    batch = [self._queue.get(timeout=0.2)]
                except queue.Empty:
                    continue
                deadline = time.monotonic() + BATCH_WINDOW
                while (left := deadline - time.monotonic()) > 0:
                    try:
                        batch.append(self._queue.get(timeout=left))
                    except queue.Empty:
                        break
                if self.mode == "reorder":
                    batch.reverse()
                for event in batch:
                    for _ in range(2 if self.mode == "duplicate" else 1):
                        self._deliver(client, event)
                    self._queue.task_done()

    def _deliver(self, client: httpx.Client, event: dict) -> None:
        body = json.dumps(event, separators=(",", ":"))
        status = None
        for pause in (0.0, *BACKOFF):
            time.sleep(pause)
            headers = {
                "Content-Type": "application/json",
                "Stripe-Signature": sign(body, self.secret),
            }
            try:
                status = client.post(self.url, content=body, headers=headers).status_code
            except httpx.HTTPError:
                status = None
            if status is not None and 200 <= status < 300:
                break
        self.delivered.append(Delivery(event["id"], event["type"], status))
