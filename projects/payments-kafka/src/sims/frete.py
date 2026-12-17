"""frete-sim: creates fictitious shipping labels and tracking. No real carrier.

- A label needs a valid NF-e access key: goods only ship with an invoice (422 without one).
- **Idempotent by order:** one label per order; the same order again returns it.
- Tracking moves on a clock: label created at once, then posted, in transit and delivered,
  one stage every `step_seconds`.
- Faults (`faults.py`): `down`, `error`, `rate_limit`, `slow`, `lost_response`, and
  `reject` (422: the carrier does not serve the address; definitive for this order).
"""

import secrets
import threading
import time

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from sims.faults import BEFORE, Faults
from sims.nfe import valid_key

STAGES = ("label_created", "posted", "in_transit", "delivered")


class FreteSim:
    def __init__(self, faults: Faults, step_seconds: float = 60.0):
        self.faults, self.step_seconds = faults, step_seconds
        self.lock = threading.Lock()
        self.labels: dict[str, dict] = {}  # order id -> label
        self.next_code = 1

    def routes(self) -> list[Route]:
        return [
            Route("/frete/v1/labels", self.create, methods=["POST"]),
            Route("/frete/v1/labels/{label_id}/tracking", self.tracking, methods=["GET"]),
        ]

    def stats(self) -> dict:
        with self.lock:
            return {"labels": len(self.labels)}

    async def create(self, request: Request) -> Response:
        fault = self.faults.take("frete")
        await self.faults.delay(fault)
        if fault and fault.mode in BEFORE:
            return _error(fault.mode, "the carrier is unavailable (simulated)", BEFORE[fault.mode])
        try:
            body = await request.json()
            order_id, invoice_key = str(body["order_id"]), str(body["invoice_key"])
        except (ValueError, KeyError, TypeError):
            return _error("invalid_request", "order_id and invoice_key are required", 400)
        if not valid_key(invoice_key):
            return _error("no_invoice", "goods only ship with a valid NF-e access key", 422)
        if fault and fault.mode == "reject":
            refused = "the carrier does not deliver to this address (simulated)"
            return _error("address_not_served", refused, 422)
        with self.lock:
            existing = self.labels.get(order_id)
            if existing:
                return JSONResponse(existing, headers={"Idempotent-Replayed": "true"})
            label = {
                "id": f"lbl_{secrets.token_hex(8)}",
                "order_id": order_id,
                "invoice_key": invoice_key,
                "tracking_code": f"FS{self.next_code:011d}",
                "carrier": "frete-sim",
                "created": time.time(),
            }
            self.next_code += 1
            self.labels[order_id] = label
        if fault and fault.mode == "lost_response":
            return _error("error", "internal error (simulated)", 500)
        return JSONResponse(label, status_code=201)

    async def tracking(self, request: Request) -> Response:
        with self.lock:
            label = next((x for x in self.labels.values()
                          if x["id"] == request.path_params["label_id"]), None)  # fmt: skip
        if label is None:
            return _error("not_found", "no such label", 404)
        reached = 1 + int((time.time() - label["created"]) / self.step_seconds)
        events = [{"status": stage, "at": label["created"] + i * self.step_seconds}
                  for i, stage in enumerate(STAGES[:reached])]  # fmt: skip
        return JSONResponse({"label": label["id"], "tracking_code": label["tracking_code"],
                             "events": events})  # fmt: skip


def _error(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)
