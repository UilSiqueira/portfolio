"""The orders API and the Stripe webhook endpoint.

    POST /orders                Idempotency-Key header required; body: customer_ref,
                                items [{sku, quantity}], payment_method
    GET  /orders/{order_id}     the saga, the payment as we and as Stripe see it, fulfillment
    POST /orders/{order_id}/retry   the operator's retry of a step that needs attention
    POST /webhooks/stripe       verified with the official SDK, then recorded once

The "Black Friday" demo, when the app runs a load controller (`load.py`):

    POST /demo/runs                     body: orders, seconds[, decline_every]; answers
                                        the run and its control token (409 while one runs)
    GET  /demo/runs/current             status, consumers and partitions, events,
                                        scoreboard: open to anyone watching
    POST /demo/runs/current/consumers   body: count (1 to 8)      } X-Run-Token header:
    POST /demo/runs/current/kill        body: consumer (optional) } only whoever started
    POST /demo/runs/current/zone        body: zone, action        } the run
    POST /demo/runs/current/stop                                  }
    GET  /demo/runs/current/series      the run so far, in a recording's format
    GET  /demo/recordings/latest        the newest recording whose scoreboard passed
    GET  /demo/recordings/{run_id}      the recording for the replay mode
    GET  /demos/kafka/                  the demo page (replay and live)

Database work runs in a thread (psycopg is synchronous here), one connection per request.
"""

import json
import logging
import re
from importlib.resources import files

import psycopg
import stripe
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from payments import load, store, stripe_events
from payments.metrics import ORDERS
from payments.store import IdempotencyConflict, InvalidOrder, Item, OrderRequest

MAX_BODY = 64 * 1024
log = logging.getLogger(__name__)


def create_app(database: str, webhook_secret: str,
               controller: load.LoadController | None = None) -> Starlette:  # fmt: skip
    def connect() -> psycopg.Connection:
        return psycopg.connect(database)

    async def create_order(request: Request) -> Response:
        key = request.headers.get("idempotency-key", "")
        if not 8 <= len(key) <= 200:
            return _error(400, "an Idempotency-Key header of 8 to 200 characters is required")
        try:
            body = json.loads(await _body(request))
            order = OrderRequest(
                customer_ref=str(body["customer_ref"]),
                items=tuple(Item(str(i["sku"]), int(i["quantity"])) for i in body["items"]),
                payment_method=str(body["payment_method"]),
            )
        except (ValueError, KeyError, TypeError):
            return _error(400, "body: customer_ref, items [{sku, quantity}], payment_method")

        def run():
            with connect() as conn:
                return store.create_order(conn, key, order)

        try:
            created = await run_in_threadpool(run)
        except IdempotencyConflict:
            return _error(409, "this Idempotency-Key was used for a different order")
        except InvalidOrder as invalid:
            return _error(422, str(invalid))
        ORDERS.labels(str(created.replayed).lower()).inc()
        body = {"order_id": created.order_id, "amount_cents": created.amount_cents}
        return JSONResponse(body, status_code=200 if created.replayed else 201)

    async def get_order(request: Request) -> Response:
        order_id = request.path_params["order_id"]

        def run():
            with connect() as conn:
                return order_view(conn, order_id)

        view = await run_in_threadpool(run)
        return JSONResponse(view) if view else _error(404, "no such order")

    async def retry(request: Request) -> Response:
        order_id = request.path_params["order_id"]

        def run():
            with connect() as conn:
                return store.retry(conn, order_id)

        try:
            decision = await run_in_threadpool(run)
        except KeyError:
            return _error(404, "no such order")
        if not decision.accepted:
            return _error(409, decision.note)
        return JSONResponse({"order_id": order_id, "retrying": str(decision.saga.in_flight),
                             "attempt": decision.saga.attempt}, status_code=202)  # fmt: skip

    async def stripe_webhook(request: Request) -> Response:
        try:
            payload = (await _body(request)).decode()
            stripe.Webhook.construct_event(
                payload, request.headers.get("stripe-signature"), webhook_secret
            )
        except (ValueError, stripe.SignatureVerificationError):
            return _error(400, "invalid payload or signature")

        def run():
            with connect() as conn:
                return stripe_events.ingest(conn, json.loads(payload))

        result = await run_in_threadpool(run)
        return JSONResponse({"received": True, "result": result})

    routes = [
        Route("/orders", create_order, methods=["POST"]),
        Route("/orders/{order_id}", get_order, methods=["GET"]),
        Route("/orders/{order_id}/retry", retry, methods=["POST"]),
        Route("/webhooks/stripe", stripe_webhook, methods=["POST"]),
    ]
    if controller is not None:
        routes += demo_routes(controller)
    return Starlette(routes=routes)


RUN_ID = re.compile(r"^[0-9a-f]{8}$")
PAGE = files("payments") / "web" / "kafka"


def demo_routes(controller: load.LoadController) -> list[Route]:
    async def start(request: Request) -> Response:
        try:
            body = json.loads(await _body(request) or b"{}")
            run = controller.start(int(body["orders"]), float(body["seconds"]),
                                   int(body.get("decline_every", 50)))  # fmt: skip
        except load.Busy:
            return _error(409, "a run is in progress: watch it at /demo/runs/current")
        except (ValueError, KeyError, TypeError) as invalid:
            return _error(400, f"body: orders, seconds[, decline_every] ({invalid})")
        return JSONResponse(run.public() | {"control_token": run.token}, status_code=201)

    async def current(_request: Request) -> Response:
        status = await run_in_threadpool(controller.status)
        return JSONResponse(status) if status else _error(404, "no run yet")

    def owner(action):
        async def endpoint(request: Request) -> Response:
            token = request.headers.get("x-run-token", "")
            try:
                body = json.loads(await _body(request) or b"{}")
                result = await run_in_threadpool(action, token, body)
            except load.Forbidden:
                return _error(403, "only whoever started the current run can do that")
            except (ValueError, KeyError, TypeError) as invalid:
                return _error(400, str(invalid))
            return JSONResponse({"ok": True, "result": result})

        return endpoint

    async def series(_request: Request) -> Response:
        data = await run_in_threadpool(controller.series)
        if data is None:
            return _error(404, "no run, or no Prometheus to read it from")
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    async def latest(_request: Request) -> Response:
        path = await run_in_threadpool(controller.latest)
        if path is None:
            return _error(404, "no recording yet")
        return Response(path.read_bytes(), media_type="application/json")

    async def recorded(request: Request) -> Response:
        run_id = request.path_params["run_id"]
        folder = controller.recordings
        path = folder / f"run-{run_id}.json" if folder and RUN_ID.match(run_id) else None
        if path is None or not path.is_file():
            return _error(404, "no such recording")
        return Response(path.read_bytes(), media_type="application/json")

    return [
        Route("/demo/runs", start, methods=["POST"]),
        Route("/demo/runs/current", current, methods=["GET"]),
        Route("/demo/runs/current/consumers", owner(
            lambda token, body: controller.scale(token, int(body["count"]))), methods=["POST"]),
        Route("/demo/runs/current/kill", owner(
            lambda token, body: controller.kill(token, str(body.get("consumer", "payment")))),
            methods=["POST"]),
        Route("/demo/runs/current/zone", owner(
            lambda token, body: controller.zone(token, str(body["zone"]), str(body["action"]))),
            methods=["POST"]),
        Route("/demo/runs/current/stop", owner(
            lambda token, _body: controller.stop(token)), methods=["POST"]),
        Route("/demo/runs/current/series", series, methods=["GET"]),
        Route("/demo/recordings/latest", latest, methods=["GET"]),
        Route("/demo/recordings/{run_id}", recorded, methods=["GET"]),
        Mount("/demos/kafka", app=StaticFiles(directory=str(PAGE), html=True)),
    ]  # fmt: skip


def order_view(conn: psycopg.Connection, order_id: str) -> dict | None:
    try:
        saga = store.get_saga(conn, order_id)
    except KeyError:
        return None
    order = conn.execute(
        "select amount_cents, currency, items from orders where order_id = %s", (order_id,)
    ).fetchone()
    payment = conn.execute(
        "select p.intent_id, p.status, s.status from payments p"
        " left join stripe_intents s on s.intent_id = p.intent_id where p.order_id = %s",
        (order_id,),
    ).fetchone()
    shipped = conn.execute(
        "select invoice_key, invoice_emission, tracking_code from fulfillments where order_id = %s",
        (order_id,),
    ).fetchone()
    return {
        "order_id": order_id,
        "amount_cents": order[0],
        "currency": order[1],
        "items": order[2],
        "saga": saga.to_dict(),
        "payment": payment and {"intent": payment[0], "status": payment[1],
                                "status_at_stripe": payment[2]},
        "fulfillment": shipped and {"invoice_key": shipped[0], "emission": shipped[1],
                                    "tracking_code": shipped[2]},
    }  # fmt: skip


async def _body(request: Request) -> bytes:
    body = await request.body()
    if len(body) > MAX_BODY:
        raise ValueError("body too large")
    return body


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)
