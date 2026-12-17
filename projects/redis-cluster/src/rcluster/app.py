"""The storm's HTTP API (`make demo`: service "storm", 127.0.0.1:8081). Same shapes as
payments-kafka's demo API, so the demo pages share their client code.

    POST /demo/runs                     body: seconds[, wait][, placement]; answers the
                                        run and a control_token; 409 while another run is on
    GET  /demo/runs/current             status, counts, events, nodes, primaries
    POST /demo/runs/current/{action}    kill-primary {shard}, partition-primary {shard},
                                        zone-down {az}, heal, reshard {method}, stop:
                                        X-Run-Token header, only whoever started the run
    GET  /demo/runs/current/series      the run so far, in a recording's format
    GET  /demo/recordings/latest        the newest recording whose scoreboard passed
    GET  /demo/recordings/{run_id}      a recording, for the replay mode
    GET  /demos/redis/                  the demo page (replay and live)
    GET  /metrics                       Prometheus
    GET  /health
"""

import json
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from rcluster import storm
from rcluster.faults import Refused

PAGE = Path(__file__).parent / "web" / "redis"
MAX_BODY = 1_024
RUN_ID = re.compile(r"[0-9a-f]{8}")
ACTIONS = ("kill-primary", "partition-primary", "zone-down", "heal", "reshard", "stop")


def create_app(controller: storm.Storm) -> Starlette:
    async def start(request: Request) -> Response:
        try:
            body = json.loads(await _body(request) or b"{}")
            seconds, wait = float(body.get("seconds", 60)), body.get("wait", True)
            if not isinstance(wait, bool):
                raise ValueError("wait: true or false")
            placement = str(body.get("placement", "right"))
            run = await run_in_threadpool(controller.start, seconds, wait, placement)
        except storm.Busy as busy:
            return _error(409, f"{busy}: watch the current run at /demo/runs/current")
        except (ValueError, TypeError) as invalid:
            return _error(400, f"body: seconds[, wait][, placement] ({invalid})")
        return JSONResponse(run.public() | {"control_token": run.token}, status_code=201)

    async def current(_request: Request) -> Response:
        status = await run_in_threadpool(controller.status)
        return JSONResponse(status) if status else _error(404, "no run yet")

    async def act(request: Request) -> Response:
        action = request.path_params["action"]
        if action not in ACTIONS:
            return _error(404, f"actions: {', '.join(ACTIONS)}")
        token = request.headers.get("x-run-token", "")
        try:
            body = json.loads(await _body(request) or b"{}")
            result = await run_in_threadpool(controller.act, token, action, body.get("shard"),
                                             body.get("az"), body.get("method"))  # fmt: skip
        except storm.Forbidden:
            return _error(403, "only whoever started the current run can do that")
        except Refused as refused:
            return _error(409, str(refused))
        except (ValueError, TypeError, AttributeError) as invalid:
            return _error(400, str(invalid))
        return JSONResponse({"ok": True, "result": result})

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
        path = folder / f"run-{run_id}.json" if folder and RUN_ID.fullmatch(run_id) else None
        if path is None or not path.is_file():
            return _error(404, "no such recording")
        return Response(path.read_bytes(), media_type="application/json")

    async def scrape(_request: Request) -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    async def health(_request: Request) -> Response:
        return JSONResponse({"ok": True})

    @asynccontextmanager
    async def lifespan(_app):
        yield
        controller.close()

    return Starlette(routes=[
        Route("/demo/runs", start, methods=["POST"]),
        Route("/demo/runs/current", current, methods=["GET"]),
        Route("/demo/runs/current/series", series, methods=["GET"]),
        Route("/demo/runs/current/{action}", act, methods=["POST"]),
        Route("/demo/recordings/latest", latest, methods=["GET"]),
        Route("/demo/recordings/{run_id}", recorded, methods=["GET"]),
        Route("/metrics", scrape, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
        Mount("/demos/redis", app=StaticFiles(directory=str(PAGE), html=True)),
    ], lifespan=lifespan)  # fmt: skip


async def _body(request: Request) -> bytes:
    body = await request.body()
    if len(body) > MAX_BODY:
        raise ValueError("body too large")
    return body


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    faults = os.environ.get("RCLUSTER_FAULTS")
    recordings = os.environ.get("RCLUSTER_RECORDINGS")
    controller = storm.Storm(
        faults=storm.HttpFaults(faults) if faults else None,
        prometheus_url=os.environ.get("RCLUSTER_PROMETHEUS"),
        recordings=Path(recordings) if recordings else None,
    )
    uvicorn.run(create_app(controller), host=os.environ.get("RCLUSTER_BIND", "127.0.0.1"),
                port=int(os.environ.get("RCLUSTER_PORT", "8081")), log_level="warning")  # fmt: skip


if __name__ == "__main__":
    main()
