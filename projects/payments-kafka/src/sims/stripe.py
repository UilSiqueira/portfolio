"""stripe-sim: the part of the Stripe API the saga uses, stateful, in Stripe's JSON shapes.

Why not the official `stripe-mock`: it is stateless, so a PaymentIntent authorized now
cannot be captured later. This simulator keeps state in memory and covers:

- PaymentIntents: create (with `confirm` and `capture_method=manual`), retrieve, capture,
  cancel; refunds. Time travel for one thing: `expire_authorizations` cancels every
  uncaptured authorization, as Stripe does 7 days after creation (status `canceled`,
  `cancellation_reason` `expired`).
- Stripe's rules: form-encoded requests, a secret key in `Authorization`, the minimum
  amount, the status a PaymentIntent must be in for each action
  (`payment_intent_unexpected_state`), test PaymentMethods that decline, error bodies
  with `type`, `code` and `decline_code`.
- **Idempotency-Key** as Stripe documents it: the same key with the same parameters
  replays the saved response (`Idempotent-Replayed: true`), including a decline; the same
  key with other parameters is an `idempotency_error`; requests that fail validation, or
  fail before running (faults), save nothing.
- Signed webhook events for each change (`webhooks.py`).

The payment service calls it through the official SDK, with only the base URL changed.
`tests/test_contract.py` checks its responses against Stripe's published OpenAPI spec.
"""

import copy
import hashlib
import json
import secrets
import threading
import time
from collections import Counter
from collections.abc import Callable
from urllib.parse import parse_qsl

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from sims.faults import BEFORE, Faults
from sims.webhooks import WebhookSender

API_VERSION = "2026-09-30.endive"  # the version of the OpenAPI spec the contract test pins
MINIMUM = {"brl": 50, "usd": 50}  # smallest amount per currency, in cents
ACCEPTED = {"pm_card_visa", "pm_card_mastercard", "pm_card_amex"}
DECLINED = {  # Stripe's test PaymentMethods: (error code, decline code)
    "pm_card_visa_chargeDeclined": ("card_declined", "generic_decline"),
    "pm_card_visa_chargeDeclinedInsufficientFunds": ("card_declined", "insufficient_funds"),
    "pm_card_visa_chargeDeclinedLostCard": ("card_declined", "lost_card"),
    "pm_card_chargeDeclinedExpiredCard": ("expired_card", None),
    "pm_card_chargeDeclinedIncorrectCvc": ("incorrect_cvc", None),
    "pm_card_chargeDeclinedProcessingError": ("processing_error", None),
}
DECLINE_MESSAGE = {
    "card_declined": "Your card was declined.",
    "expired_card": "Your card has expired.",
    "incorrect_cvc": "Your card's security code is incorrect.",
    "processing_error": "An error occurred while processing your card. Try again in a little bit.",
}
CANCELABLE = {"requires_payment_method", "requires_capture", "requires_confirmation",
              "requires_action", "processing"}  # fmt: skip
CANCELLATION_REASONS = {"duplicate", "fraudulent", "requested_by_customer", "abandoned"}


class StripeError(Exception):
    def __init__(self, status: int, error: dict, saved: bool = True):
        super().__init__(error.get("message", ""))
        self.status, self.error, self.saved = status, error, saved


def invalid(message: str, param: str | None = None, code: str | None = None,
            saved: bool = False) -> StripeError:  # fmt: skip
    error = {"type": "invalid_request_error", "message": message}
    if param:
        error["param"] = param
    if code:
        error["code"] = code
    return StripeError(400 if code != "resource_missing" else 404, error, saved)


def parse_form(body: bytes) -> dict:
    """Stripe's form encoding: `a=1`, `metadata[k]=v`, `expand[]=x` or `expand[0]=x`."""
    params: dict = {}
    for key, value in parse_qsl(body.decode(), keep_blank_values=True):
        if "[" in key and key.endswith("]"):
            name, inner = key[:-1].split("[", 1)
            if inner == "" or inner.isdigit():
                params.setdefault(name, []).append(value)
            else:
                params.setdefault(name, {})[inner] = value
        else:
            params[key] = value
    return params


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(12)}"


class StripeSim:
    def __init__(self, faults: Faults, webhooks: WebhookSender):
        self.faults, self.webhooks = faults, webhooks
        self.lock = threading.Lock()
        self.intents: dict[str, dict] = {}
        self.refunds: dict[str, dict] = {}
        self.events: list[dict] = []
        self.saved: dict[str, tuple[str, int, dict]] = {}  # key -> (request hash, status, body)
        self.captures: Counter[str] = Counter()  # intent id -> successful captures
        self.replays = 0  # requests answered from a saved idempotent response

    def routes(self) -> list[Route]:
        intents, post, get = "/v1/payment_intents", ["POST"], ["GET"]
        return [
            Route(intents, self._endpoint(self.create_intent), methods=post),
            Route(f"{intents}/{{id}}", self._endpoint(self.retrieve_intent), methods=get),
            Route(f"{intents}/{{id}}/capture", self._endpoint(self.capture), methods=post),
            Route(f"{intents}/{{id}}/cancel", self._endpoint(self.cancel), methods=post),
            Route("/v1/refunds", self._endpoint(self.create_refund), methods=post),
        ]

    def stats(self) -> dict:
        with self.lock:
            captured = Counter(
                intent["metadata"].get("order_id", intent["id"])
                for intent in self.intents.values()
                if intent["status"] == "succeeded"
            )
            return {
                "payment_intents": len(self.intents),
                "by_status": dict(Counter(i["status"] for i in self.intents.values())),
                "captured_orders": len(captured),
                "orders_charged_twice": sum(1 for n in captured.values() if n > 1),
                "refunds": len(self.refunds),
                "idempotent_replays": self.replays,
                "events": len(self.events),
            }

    # The HTTP layer: auth, faults, latency, idempotency.

    def _endpoint(self, action: Callable[[str | None, dict], tuple[int, dict]]):
        async def endpoint(request: Request) -> Response:
            if not request.headers.get("authorization", "").startswith("Bearer sk_"):
                return JSONResponse({"error": {"type": "invalid_request_error",
                                               "message": "Invalid API Key provided."}},
                                    status_code=401)  # fmt: skip
            write = request.method == "POST"
            fault = self.faults.take("stripe") if write else None
            await self.faults.delay(fault)
            if fault and fault.mode in BEFORE:
                return _failure(fault.mode)
            params = parse_form(await request.body()) if write else {}
            key = request.headers.get("idempotency-key") if write else None
            status, body, replayed = self._run(action, request, params, key)
            if fault and fault.mode == "lost_response":
                return _failure("error")  # the work is done and saved; the reply is lost
            headers = {"Idempotent-Replayed": "true"} if replayed else {}
            if key:
                headers["Idempotency-Key"] = key
            return JSONResponse(body, status_code=status, headers=headers)

        return endpoint

    def _run(self, action, request: Request, params: dict, key: str | None):
        fingerprint = hashlib.sha256(
            json.dumps([request.url.path, params], sort_keys=True).encode()
        ).hexdigest()
        with self.lock:
            if key and key in self.saved:
                saved_hash, status, body = self.saved[key]
                if saved_hash != fingerprint:
                    message = ("Keys for idempotent requests can only be used with the same "
                               "parameters they were first used with.")  # fmt: skip
                    return 400, {"error": {"type": "idempotency_error", "message": message}}, False
                self.replays += 1
                return status, copy.deepcopy(body), True
            try:
                status, body = action(request.path_params.get("id"), params, key)
            except StripeError as error:
                status, body = error.status, {"error": error.error}
                if not error.saved:
                    return status, body, False
            if key:
                self.saved[key] = (fingerprint, status, copy.deepcopy(body))
            return status, body, False

    # The API. Each action runs under the lock and returns (status, body).

    def create_intent(self, _id, params: dict, key: str | None) -> tuple[int, dict]:
        amount = _integer(params, "amount")
        currency = params.get("currency", "").lower()
        if currency not in MINIMUM:
            raise invalid(f"Invalid currency: {currency or '(none)'}.", "currency")
        if amount < MINIMUM[currency]:
            message = f"Amount must be at least {MINIMUM[currency]} {currency} cents."
            raise invalid(message, "amount", "amount_too_small")
        capture_method = params.get("capture_method", "automatic_async")
        if capture_method not in ("automatic", "automatic_async", "manual"):
            raise invalid(f"Invalid capture_method: {capture_method}.", "capture_method")
        method = params.get("payment_method")
        if method is not None and method not in ACCEPTED and method not in DECLINED:
            raise invalid(f"No such PaymentMethod: '{method}'", "payment_method",
                          "resource_missing")  # fmt: skip
        now = int(time.time())
        intent = {
            "id": new_id("pi"),
            "object": "payment_intent",
            "amount": amount,
            "amount_capturable": 0,
            "amount_received": 0,
            "canceled_at": None,
            "cancellation_reason": None,
            "capture_method": capture_method,
            "confirmation_method": "automatic",
            "created": now,
            "currency": currency,
            "description": params.get("description"),
            "last_payment_error": None,
            "latest_charge": None,
            "livemode": False,
            "metadata": params.get("metadata", {}),
            "payment_method": method,
            "payment_method_types": ["card"],
            "status": "requires_payment_method" if method is None else "requires_confirmation",
        }
        self.intents[intent["id"]] = intent
        self._event("payment_intent.created", intent, key)
        if params.get("confirm") != "true" or method is None:
            return 200, copy.deepcopy(intent)
        if method in DECLINED:
            code, decline = DECLINED[method]
            error = {"type": "card_error", "code": code, "message": DECLINE_MESSAGE[code]}
            if decline:
                error["decline_code"] = decline
            intent.update(status="requires_payment_method", latest_charge=new_id("ch"),
                          last_payment_error=dict(error))  # fmt: skip
            self._event("payment_intent.payment_failed", intent, key)
            raise StripeError(402, error | {"payment_intent": copy.deepcopy(intent)})
        intent["latest_charge"] = new_id("ch")
        if capture_method == "manual":
            intent.update(status="requires_capture", amount_capturable=amount)
            self._event("payment_intent.amount_capturable_updated", intent, key)
        else:
            intent.update(status="succeeded", amount_received=amount)
            self.captures[intent["id"]] += 1
            self._event("payment_intent.succeeded", intent, key)
        return 200, copy.deepcopy(intent)

    def retrieve_intent(self, intent_id: str, _params, _key) -> tuple[int, dict]:
        return 200, copy.deepcopy(self._intent(intent_id))

    def capture(self, intent_id: str, params: dict, key: str | None) -> tuple[int, dict]:
        intent = self._intent(intent_id)
        if intent["status"] != "requires_capture":
            raise _unexpected(intent, "capture")
        amount = _integer(params, "amount_to_capture", default=intent["amount_capturable"])
        if not 0 < amount <= intent["amount_capturable"]:
            raise invalid("amount_to_capture must be at most the amount capturable.",
                          "amount_to_capture")  # fmt: skip
        intent.update(status="succeeded", amount_received=amount, amount_capturable=0)
        self.captures[intent_id] += 1
        self._event("payment_intent.succeeded", intent, key)
        return 200, copy.deepcopy(intent)

    def cancel(self, intent_id: str, params: dict, key: str | None) -> tuple[int, dict]:
        intent = self._intent(intent_id)
        if intent["status"] not in CANCELABLE:
            raise _unexpected(intent, "cancel")
        reason = params.get("cancellation_reason")
        if reason is not None and reason not in CANCELLATION_REASONS:
            raise invalid(f"Invalid cancellation_reason: {reason}.", "cancellation_reason")
        intent.update(status="canceled", canceled_at=int(time.time()),
                      cancellation_reason=reason, amount_capturable=0)  # fmt: skip
        self._event("payment_intent.canceled", intent, key)
        return 200, copy.deepcopy(intent)

    def expire_authorizations(self) -> int:
        """What Stripe does to an uncaptured PaymentIntent 7 days after its creation."""
        with self.lock:
            waiting = [i for i in self.intents.values() if i["status"] == "requires_capture"]
            for intent in waiting:
                intent.update(status="canceled", canceled_at=int(time.time()),
                              cancellation_reason="expired", amount_capturable=0)  # fmt: skip
                self._event("payment_intent.canceled", intent, None)
        return len(waiting)

    def create_refund(self, _id, params: dict, key: str | None) -> tuple[int, dict]:
        intent = self._intent(params.get("payment_intent", ""), param="payment_intent")
        if intent["status"] != "succeeded":
            raise _unexpected(intent, "refund")
        refunded = sum(r["amount"] for r in self.refunds.values()
                       if r["payment_intent"] == intent["id"])  # fmt: skip
        left = intent["amount_received"] - refunded
        amount = _integer(params, "amount", default=left)
        if not 0 < amount <= left:
            raise invalid(f"Refund amount must be between 1 and {left}.", "amount",
                          "amount_too_large", saved=True)  # fmt: skip
        refund = {
            "id": new_id("re"),
            "object": "refund",
            "amount": amount,
            "charge": intent["latest_charge"],
            "created": int(time.time()),
            "currency": intent["currency"],
            "metadata": params.get("metadata", {}),
            "payment_intent": intent["id"],
            "reason": params.get("reason"),
            "status": "succeeded",
        }
        self.refunds[refund["id"]] = refund
        self._event("refund.created", refund, key)
        return 200, copy.deepcopy(refund)

    def _intent(self, intent_id: str, param: str = "intent") -> dict:
        intent = self.intents.get(intent_id)
        if intent is None:
            raise invalid(f"No such payment_intent: '{intent_id}'", param, "resource_missing")
        return intent

    def _event(self, kind: str, obj: dict, key: str | None) -> None:
        event = {
            "id": new_id("evt"),
            "object": "event",
            "api_version": API_VERSION,
            "created": int(time.time()),
            "data": {"object": copy.deepcopy(obj)},
            "livemode": False,
            "pending_webhooks": 1 if self.webhooks.url else 0,
            "request": {"id": new_id("req"), "idempotency_key": key},
            "type": kind,
        }
        self.events.append(event)
        self.webhooks.send(event)


def _integer(params: dict, name: str, default: int | None = None) -> int:
    raw = params.get(name)
    if raw is None and default is not None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise invalid(f"Invalid integer: {raw}", name) from None


def _unexpected(intent: dict, action: str) -> StripeError:
    message = (f"This PaymentIntent's {action} could not be performed because it has a status"
               f" of {intent['status']}.")  # fmt: skip
    error = {"type": "invalid_request_error", "code": "payment_intent_unexpected_state",
             "message": message, "payment_intent": copy.deepcopy(intent)}  # fmt: skip
    return StripeError(400, error)


def _failure(mode: str) -> JSONResponse:
    status = BEFORE[mode]
    kind = "invalid_request_error" if status == 429 else "api_error"
    message = {503: "Stripe is temporarily unavailable (simulated).",
               500: "An unknown error occurred (simulated).",
               429: "Too many requests hit the API too quickly (simulated)."}[status]  # fmt: skip
    error = {"type": kind, "message": message} | ({"code": "rate_limit"} if status == 429 else {})
    return JSONResponse({"error": error}, status_code=status)
