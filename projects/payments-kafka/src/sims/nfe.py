"""nfe-sim: issues fictitious NF-e invoices. No connection to any tax authority.

- The access key has the real layout (44 digits: state, year and month, issuer CNPJ,
  model 55, series, number, emission type, random code, mod-11 check digit), with an
  all-zero CNPJ, so it is valid in form and obviously not a real invoice.
- **Idempotent by order:** one invoice per order. The same order again returns the same
  invoice (`Idempotent-Replayed: true`); the same order with another amount is a 409.
- Faults (`faults.py`): `down` (the tax authority is unavailable, 503), `reject` (422,
  the invoice is refused and nothing is issued), `contingency` (issued in contingency
  mode: valid for shipping, no authorization protocol yet).
"""

import secrets
import threading
from datetime import UTC, datetime

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from sims.faults import BEFORE, Faults

STATE = "35"  # the issuer's state code
ISSUER_CNPJ = "0" * 14  # deliberately not a real company
MODEL = "55"  # NF-e
SERIES = 1
EMISSION = {"normal": "1", "contingency": "6"}


def check_digit(digits43: str) -> str:
    """Mod 11 with weights 2..9 from the right; a remainder of 0 or 1 gives 0."""
    total = sum(int(d) * (2 + i % 8) for i, d in enumerate(reversed(digits43)))
    remainder = total % 11
    return "0" if remainder < 2 else str(11 - remainder)


def valid_key(key: str) -> bool:
    return len(key) == 44 and key.isdigit() and check_digit(key[:43]) == key[43]


def access_key(number: int, emission: str, when: datetime) -> str:
    body = (f"{STATE}{when:%y%m}{ISSUER_CNPJ}{MODEL}{SERIES:03d}{number:09d}"
            f"{EMISSION[emission]}{secrets.randbelow(10**8):08d}")  # fmt: skip
    return body + check_digit(body)


class NfeSim:
    def __init__(self, faults: Faults):
        self.faults = faults
        self.lock = threading.Lock()
        self.invoices: dict[str, dict] = {}  # order id -> invoice
        self.rejected = 0
        self.number = 0

    def routes(self) -> list[Route]:
        return [
            Route("/nfe/v1/invoices", self.issue, methods=["POST"]),
            Route("/nfe/v1/invoices/{order_id}", self.get, methods=["GET"]),
        ]

    def stats(self) -> dict:
        with self.lock:
            return {"invoices": len(self.invoices), "rejected": self.rejected,
                    "contingency": sum(i["emission"] == "contingency"
                                       for i in self.invoices.values())}  # fmt: skip

    async def issue(self, request: Request) -> Response:
        fault = self.faults.take("nfe")
        await self.faults.delay(fault)
        if fault and fault.mode in BEFORE:
            return _error(
                fault.mode, "the tax authority is unavailable (simulated)", BEFORE[fault.mode]
            )
        try:
            body = await request.json()
            order_id, amount = str(body["order_id"]), int(body["amount_cents"])
            items = body["items"]
        except (ValueError, KeyError, TypeError):
            return _error("invalid_request", "order_id, amount_cents and items are required", 400)
        if amount <= 0 or not items:
            return _error("invalid_invoice", "the amount and the items cannot be empty", 422)
        with self.lock:
            existing = self.invoices.get(order_id)
            if existing:
                if existing["amount_cents"] != amount:
                    return _error("conflict", "this order was invoiced with another amount", 409)
                return JSONResponse(existing, headers={"Idempotent-Replayed": "true"})
            if fault and fault.mode == "reject":
                self.rejected += 1
                return _error("rejected", "the tax authority rejected the invoice (simulated)", 422)
            self.number += 1
            emission = "contingency" if fault and fault.mode == "contingency" else "normal"
            now = datetime.now(UTC)
            invoice = {
                "id": f"nfe_{secrets.token_hex(8)}",
                "order_id": order_id,
                "number": self.number,
                "series": SERIES,
                "access_key": access_key(self.number, emission, now),
                "protocol": None
                if emission == "contingency"
                else f"{secrets.randbelow(10**15):015d}",
                "status": "authorized",
                "emission": emission,
                "amount_cents": amount,
                "issued_at": now.isoformat(timespec="seconds"),
            }
            self.invoices[order_id] = invoice
        if fault and fault.mode == "lost_response":
            return _error("error", "internal error (simulated)", 500)
        return JSONResponse(invoice, status_code=201)

    async def get(self, request: Request) -> Response:
        with self.lock:
            invoice = self.invoices.get(request.path_params["order_id"])
        if invoice is None:
            return _error("not_found", "no invoice for this order", 404)
        return JSONResponse(invoice)


def _error(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)
