"""Fulfillment service: issues the NF-e (nfe-sim), then the shipping label (frete-sim).

Both steps come after the capture, so neither is ever compensated: a definitive refusal
(422, 409) replies "failed" and the saga waits for an operator; an outage (429, 5xx,
timeout) raises and the message goes through the retry topics, until the provider's
circuit breaker opens and the consumer pauses (`breaker.py`). Both providers are
idempotent by order, and the service also sends the command's idempotency key.

Same transaction rule as the payment service: claim, call, record and reply commit
together, or none of them does.
"""

from dataclasses import dataclass, field

import httpx
from psycopg import Connection

from payments.breaker import Breakers, ProviderUnavailable
from payments.saga import Outcome, Reply, Step
from payments.store import claim, queue_reply

CONSUMER = "fulfillment"
REFUSED = {409, 422}  # definitive for this order; anything else that is not 2xx is retried


@dataclass
class FulfillmentService:
    http: httpx.Client
    nfe_url: str  # base URL of nfe-sim
    frete_url: str  # base URL of frete-sim
    breakers: Breakers = field(default_factory=Breakers)  # shared with the workers

    def __call__(self, conn: Connection, command: dict) -> None:
        with conn.transaction():
            if not claim(conn, CONSUMER, command["command_id"]):
                return
            if command["action"] == Step.INVOICE:
                reply = self._invoice(conn, command)
            elif command["action"] == Step.LABEL:
                reply = self._label(conn, command)
            else:
                raise ValueError(f"fulfillment cannot handle {command['action']!r}")
            queue_reply(conn, reply)

    def _invoice(self, conn: Connection, command: dict) -> Reply:
        order_id, order = command["order_id"], command["order"]
        body = {"order_id": order_id, "amount_cents": order["amount_cents"],
                "items": order["items"], "customer_ref": order["customer_ref"]}  # fmt: skip
        response = self._post("nfe", f"{self.nfe_url}/nfe/v1/invoices", body, command)
        if response.status_code in REFUSED:
            return _failed(command, f"invoice refused: {_message(response)}")
        invoice = response.json()
        conn.execute(
            "insert into fulfillments (order_id, invoice_key, invoice_protocol, invoice_emission)"
            " values (%s, %s, %s, %s) on conflict (order_id) do update set"
            " invoice_key = excluded.invoice_key, invoice_protocol = excluded.invoice_protocol,"
            " invoice_emission = excluded.invoice_emission, updated_at = now()",
            (order_id, invoice["access_key"], invoice["protocol"], invoice["emission"]),
        )
        return _ok(command, {"access_key": invoice["access_key"], "emission": invoice["emission"]})

    def _label(self, conn: Connection, command: dict) -> Reply:
        order_id = command["order_id"]
        row = conn.execute(
            "select invoice_key from fulfillments where order_id = %s", (order_id,)
        ).fetchone()
        if row is None or row[0] is None:
            return _failed(command, "no invoice recorded for this order")
        body = {"order_id": order_id, "invoice_key": row[0], "items": command["order"]["items"]}
        response = self._post("frete", f"{self.frete_url}/frete/v1/labels", body, command)
        if response.status_code in REFUSED:
            return _failed(command, f"label refused: {_message(response)}")
        label = response.json()
        conn.execute(
            "update fulfillments set label_id = %s, tracking_code = %s, updated_at = now()"
            " where order_id = %s",
            (label["id"], label["tracking_code"], order_id),
        )
        return _ok(command, {"tracking_code": label["tracking_code"]})

    def _post(self, provider: str, url: str, body: dict, command: dict) -> httpx.Response:
        headers = {"Idempotency-Key": command["idempotency_key"]}
        with self.breakers.guard(provider):
            response = self.http.post(url, json=body, headers=headers)
            if not response.is_success and response.status_code not in REFUSED:
                raise ProviderUnavailable(
                    f"{provider} answered {response.status_code}: {_message(response)}"
                )
        return response


def _message(response: httpx.Response) -> str:
    try:
        return response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return response.text[:200]


def _ok(command: dict, data: dict) -> Reply:
    return Reply(command["order_id"], command["command_id"], Outcome.OK, data=data)


def _failed(command: dict, reason: str) -> Reply:
    return Reply(command["order_id"], command["command_id"], Outcome.FAILED, reason)
