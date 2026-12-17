"""One app serves the three simulators (to save memory, as `PLAN.md` decides):

    /v1/...          stripe-sim (the paths of the Stripe API)
    /nfe/v1/...      nfe-sim
    /frete/v1/...    frete-sim
    /_sim/...        control: faults, webhook mode, stats, expiring Stripe authorizations

    python -m sims   # port 12111; settings from SIM_* environment variables

The control endpoints have no authentication: the simulators are for local runs and
tests, and in the cloud they stay on the private network, never behind the public URL.
The webhook URL comes from configuration only, so the control API cannot point the
simulator at another host.
"""

import contextlib
import os
from dataclasses import asdict, dataclass

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from sims.faults import Fault, Faults
from sims.frete import FreteSim
from sims.nfe import NfeSim
from sims.stripe import StripeSim
from sims.webhooks import WebhookSender

DEFAULT_WEBHOOK_SECRET = "whsec_simulator_local"  # not a secret: the simulator's own value


@dataclass
class Sims:
    faults: Faults
    webhooks: WebhookSender
    stripe: StripeSim
    nfe: NfeSim
    frete: FreteSim

    def stats(self) -> dict:
        sent = self.webhooks.delivered
        return {
            "stripe": self.stripe.stats(),
            "nfe": self.nfe.stats(),
            "frete": self.frete.stats(),
            "webhooks": {"mode": self.webhooks.mode, "sent": len(sent),
                         "failed": sum(1 for d in sent if not d.status or d.status >= 300)},
            "faults": {target: asdict(f) for target, f in self.faults.active().items()},
        }  # fmt: skip


def create_app(
    webhook_url: str | None = None,
    webhook_secret: str = DEFAULT_WEBHOOK_SECRET,
    latency_ms: float = 0.0,
    tracking_step_seconds: float = 60.0,
) -> Starlette:
    faults = Faults(latency_ms)
    webhooks = WebhookSender(webhook_url, webhook_secret)
    sims = Sims(faults, webhooks, StripeSim(faults, webhooks), NfeSim(faults),
                FreteSim(faults, tracking_step_seconds))  # fmt: skip

    async def set_fault(request: Request) -> Response:
        try:
            body = await request.json()
            fault = Fault(body["mode"], body.get("count"), float(body.get("seconds", 0)))
            faults.set(body["target"], fault)
        except (ValueError, KeyError, TypeError) as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        return JSONResponse({"target": body["target"], **asdict(fault)})

    async def clear_faults(request: Request) -> Response:
        faults.clear(request.query_params.get("target"))
        return Response(status_code=204)

    async def set_webhooks(request: Request) -> Response:
        try:
            webhooks.set_mode((await request.json())["mode"])
        except (ValueError, KeyError, TypeError) as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        return JSONResponse({"mode": webhooks.mode})

    async def expire(_request: Request) -> Response:
        return JSONResponse({"expired": sims.stripe.expire_authorizations()})

    async def stats(_request: Request) -> Response:
        return JSONResponse(sims.stats())

    async def health(_request: Request) -> Response:
        return JSONResponse({"ok": True})

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        webhooks.start()
        yield
        webhooks.stop()

    routes = [
        *sims.stripe.routes(),
        *sims.nfe.routes(),
        *sims.frete.routes(),
        Route("/_sim/faults", set_fault, methods=["POST"]),
        Route("/_sim/faults", clear_faults, methods=["DELETE"]),
        Route("/_sim/webhooks", set_webhooks, methods=["POST"]),
        Route("/_sim/stats", stats, methods=["GET"]),
        Route("/_sim/stripe/expire", expire, methods=["POST"]),
        Route("/healthz", health, methods=["GET"]),
    ]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.sims = sims
    return app


def from_env() -> Starlette:
    return create_app(
        webhook_url=os.environ.get("SIM_STRIPE_WEBHOOK_URL") or None,
        webhook_secret=os.environ.get("SIM_STRIPE_WEBHOOK_SECRET", DEFAULT_WEBHOOK_SECRET),
        latency_ms=float(os.environ.get("SIM_LATENCY_MS", "0")),
        tracking_step_seconds=float(os.environ.get("SIM_TRACKING_STEP_SECONDS", "60")),
    )
