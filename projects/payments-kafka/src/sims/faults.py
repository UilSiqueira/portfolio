"""Failures on command, shared by the three simulators.

A fault is set per simulator ("stripe", "nfe", "frete") and applies to its write requests
(POST) only, so reads used for reconciliation keep working. `count` limits it to the next
N writes; without it the fault stays until cleared.

Modes, checked before the request runs:
- `down`: 503, the provider is unavailable (nothing happens)
- `error`: 500 (nothing happens)
- `rate_limit`: 429 (nothing happens)
- `slow`: wait `seconds`, then run normally (to trip a client timeout)

Modes the simulator applies itself:
- `lost_response`: the request **runs**, then the reply is a 500, as if the connection
  dropped after the provider did the work. The only safe retry is one with the same
  idempotency key.
- `reject` (nfe-sim): the tax authority rejects the invoice (422)
- `contingency` (nfe-sim): the invoice is issued in contingency mode
"""

import asyncio
import random
import threading
from dataclasses import dataclass, replace

TARGETS = ("stripe", "nfe", "frete")
BEFORE = {"down": 503, "error": 500, "rate_limit": 429}
MODES = (*BEFORE, "slow", "lost_response", "reject", "contingency")


@dataclass(frozen=True)
class Fault:
    mode: str
    count: int | None = None  # the next N writes; None: until cleared
    seconds: float = 0.0  # for `slow`


class Faults:
    def __init__(self, latency_ms: float = 0.0):
        self._lock = threading.Lock()
        self._active: dict[str, Fault] = {}
        self.latency_ms = latency_ms  # median of the sampled latency on every write

    def set(self, target: str, fault: Fault) -> None:
        if target not in TARGETS:
            raise ValueError(f"target must be one of {', '.join(TARGETS)}")
        if fault.mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        if fault.count is not None and fault.count < 1:
            raise ValueError("count must be at least 1")
        with self._lock:
            self._active[target] = fault

    def clear(self, target: str | None = None) -> None:
        with self._lock:
            if target is None:
                self._active.clear()
            else:
                self._active.pop(target, None)

    def active(self) -> dict[str, Fault]:
        with self._lock:
            return dict(self._active)

    def take(self, target: str) -> Fault | None:
        """The fault for this write, if any; uses up one of its count."""
        with self._lock:
            fault = self._active.get(target)
            if fault is None:
                return None
            if fault.count is not None:
                if fault.count <= 1:
                    del self._active[target]
                else:
                    self._active[target] = replace(fault, count=fault.count - 1)
            return fault

    async def delay(self, fault: Fault | None) -> None:
        """Sampled latency (log-normal around the median: most calls fast, a long tail),
        plus the `slow` fault's wait."""
        seconds = fault.seconds if fault and fault.mode == "slow" else 0.0
        if self.latency_ms > 0:
            seconds += random.lognormvariate(0, 0.5) * self.latency_ms / 1000
        if seconds > 0:
            await asyncio.sleep(seconds)
