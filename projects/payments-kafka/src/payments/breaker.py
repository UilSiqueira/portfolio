"""Circuit breakers, one per provider ("stripe", "nfe", "frete").

When a provider is down, retrying each message on its own wastes the retry topics and
fills the DLQ with messages that have nothing wrong with them. The breaker counts
outages in a row; at the threshold it **opens**, the call is not even attempted, and the
worker pauses its consumer: messages wait in the topic, in order, at no cost.

    closed ──(threshold outages in a row)──► open ──(cooldown)──► half-open
      ▲                                       ▲                       │
      └──────────── the probe succeeds ───────┼── the probe fails ────┘

In half-open, one call (the probe) goes through; everyone else keeps waiting. A refusal
(a declined card, a rejected invoice) is not an outage: the provider answered.
"""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx
import stripe

from payments.metrics import PROVIDER_CALLS, PROVIDER_SECONDS

THRESHOLD = 3  # outages in a row
COOLDOWN = 10.0  # seconds open before a probe
PROBE_WAIT = 0.5  # seconds the others wait while a probe is in flight


class ProviderUnavailable(Exception):
    """A provider is unreachable or answered with a status worth retrying (429, 5xx)."""


class CircuitOpen(Exception):
    """The breaker is open: the call was not made. Pause until `retry_at` (monotonic)."""

    def __init__(self, provider: str, retry_at: float):
        super().__init__(f"circuit for {provider} is open")
        self.provider, self.retry_at = provider, retry_at


def is_outage(error: BaseException) -> bool:
    """Errors that say the provider is down, as opposed to "no" for this request."""
    return isinstance(error, (ProviderUnavailable, httpx.TransportError,
                              stripe.APIConnectionError, stripe.APIError,
                              stripe.RateLimitError))  # fmt: skip


@dataclass
class CircuitBreaker:
    provider: str
    threshold: int = THRESHOLD
    cooldown: float = COOLDOWN
    clock: Callable[[], float] = time.monotonic
    state: str = "closed"
    failures: int = 0
    opened_at: float = 0.0
    probing: bool = False
    opened: int = 0  # times it opened, for stats
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def before(self) -> None:
        with self._lock:
            if self.state == "closed":
                return
            now = self.clock()
            if self.state == "open":
                if now < self.opened_at + self.cooldown:
                    raise CircuitOpen(self.provider, self.opened_at + self.cooldown)
                self.state = "half_open"
            if self.probing:
                raise CircuitOpen(self.provider, now + PROBE_WAIT)
            self.probing = True  # this call is the probe

    def success(self) -> None:
        with self._lock:
            self.state, self.failures, self.probing = "closed", 0, False

    def failure(self) -> bool:
        """Record an outage; True if the breaker is open now."""
        with self._lock:
            self.failures += 1
            self.probing = False
            if self.state == "half_open" or self.failures >= self.threshold:
                if self.state != "open":
                    self.opened += 1
                self.state, self.opened_at = "open", self.clock()
            return self.state == "open"

    def release(self) -> None:
        """The call ended without telling anything about the provider (e.g. a bug here)."""
        with self._lock:
            self.probing = False


@dataclass
class Breakers:
    threshold: int = THRESHOLD
    cooldown: float = COOLDOWN
    clock: Callable[[], float] = time.monotonic
    _by_provider: dict[str, CircuitBreaker] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __getitem__(self, provider: str) -> CircuitBreaker:
        with self._lock:
            if provider not in self._by_provider:
                self._by_provider[provider] = CircuitBreaker(provider, self.threshold,
                                                             self.cooldown, self.clock)  # fmt: skip
            return self._by_provider[provider]

    @contextmanager
    def guard(self, provider: str) -> Iterator[None]:
        """Wrap one call to `provider`. Raises CircuitOpen instead of calling when open, and
        turns the outage that opens the breaker into CircuitOpen too."""
        breaker = self[provider]
        try:
            breaker.before()
        except CircuitOpen:
            PROVIDER_CALLS.labels(provider, "open").inc()
            raise
        started = time.monotonic()
        try:
            yield
        except Exception as error:
            if is_outage(error):
                PROVIDER_CALLS.labels(provider, "outage").inc()
                if breaker.failure():
                    raise CircuitOpen(provider, breaker.opened_at + breaker.cooldown) from error
            elif isinstance(error, stripe.StripeError):
                PROVIDER_CALLS.labels(provider, "refused").inc()
                PROVIDER_SECONDS.labels(provider).observe(time.monotonic() - started)
                breaker.success()  # a refusal: the provider is up
            else:
                PROVIDER_CALLS.labels(provider, "error").inc()
                breaker.release()
            raise
        PROVIDER_CALLS.labels(provider, "ok").inc()
        PROVIDER_SECONDS.labels(provider).observe(time.monotonic() - started)
        breaker.success()

    def snapshot(self) -> dict[str, dict]:
        with self._lock:
            return {name: {"state": b.state, "failures": b.failures, "opened": b.opened}
                    for name, b in self._by_provider.items()}  # fmt: skip
