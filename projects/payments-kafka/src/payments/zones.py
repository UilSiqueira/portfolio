"""The "take down an AZ" button, kept away from everything else.

Killing a broker needs the Docker socket, which is root on the machine. So only this small
service holds it, in its own container, and it can do one thing: kill or start the broker
of one logical AZ (a container of this compose project with an `az` label). It takes a
zone down only while all three are healthy, so two are never down at once (that would
also lose the KRaft quorum), and it brings the zone back by itself after
`RESTORE_AFTER` seconds, so a visitor cannot leave the cluster degraded.

    python -m payments.zones      # in compose: service "zones", no published port

    GET  /zones                   {"az-a": "up", "az-b": "down", ...}
    POST /zones/{az}/down         409 unless every zone is healthy
    POST /zones/{az}/up

The socket is spoken to with the standard library (HTTP over a unix socket): no Docker
SDK, nothing more to trust.
"""

import http.client
import json
import logging
import os
import socket
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
PROJECT = os.environ.get("ZONES_PROJECT", "payments")  # compose project name
PORT = int(os.environ.get("ZONES_PORT", "8090"))
RESTORE_AFTER = float(os.environ.get("ZONES_RESTORE_AFTER", "60"))
log = logging.getLogger(__name__)


class Refused(Exception):
    """Not allowed now: unknown zone, or another zone is not healthy."""


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float = 10.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class DockerAPI:
    """The three Docker Engine calls this service needs."""

    def __init__(self, path: str = SOCKET, project: str = PROJECT) -> None:
        self.path, self.project = path, project

    def _call(self, method: str, url: str) -> tuple[int, bytes]:
        connection = _UnixConnection(self.path)
        try:
            connection.request(method, url)
            answer = connection.getresponse()
            return answer.status, answer.read()
        finally:
            connection.close()

    def brokers(self) -> dict[str, dict]:
        """az -> {"id", "running", "health"} for this project's containers with an az label."""
        filters = json.dumps({"label": ["az", f"com.docker.compose.project={self.project}"]})
        status, body = self._call("GET", "/containers/json?all=1&filters="
                                  + urllib.parse.quote(filters))  # fmt: skip
        if status != 200:
            raise RuntimeError(f"docker: {status} {body[:200]!r}")
        found = {}
        for container in json.loads(body):
            health = "none"
            if "(healthy)" in container.get("Status", ""):
                health = "healthy"
            elif "(health: starting)" in container.get("Status", ""):
                health = "starting"
            elif "(unhealthy)" in container.get("Status", ""):
                health = "unhealthy"
            found[container["Labels"]["az"]] = {"id": container["Id"],
                                                "running": container["State"] == "running",
                                                "health": health}  # fmt: skip
        return found

    def kill(self, container_id: str) -> None:
        status, body = self._call("POST", f"/containers/{container_id}/kill")
        if status not in (204, 409):  # 409: not running already
            raise RuntimeError(f"docker kill: {status} {body[:200]!r}")

    def start(self, container_id: str) -> None:
        status, body = self._call("POST", f"/containers/{container_id}/start")
        if status not in (204, 304):  # 304: already running
            raise RuntimeError(f"docker start: {status} {body[:200]!r}")


@dataclass
class Zones:
    docker: DockerAPI
    restore_after: float = RESTORE_AFTER
    timer: Callable[[float, Callable[[], None]], object] = field(
        default=lambda delay, action: _daemon_timer(delay, action)
    )
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def state(self) -> dict[str, str]:
        """az -> "up" (running and healthy), "starting" or "down"."""
        return {az: ("down" if not b["running"] else "up" if b["health"] in ("healthy", "none")
                     else "starting")
                for az, b in sorted(self.docker.brokers().items())}  # fmt: skip

    def down(self, az: str) -> dict[str, str]:
        with self._lock:
            brokers = self.docker.brokers()
            if az not in brokers:
                raise Refused(f"no zone {az}")
            if any(not b["running"] or b["health"] not in ("healthy", "none")
                   for b in brokers.values()):  # fmt: skip
                raise Refused("only one zone down at a time: wait until every broker is healthy")
            self.docker.kill(brokers[az]["id"])
            for _ in range(50):  # kill returns once the signal is sent, not once it stopped
                if not self.docker.brokers()[az]["running"]:
                    break
                time.sleep(0.2)
            log.warning("zone %s down; back by itself in %.0f s", az, self.restore_after)
            self.timer(self.restore_after, lambda: self._restore(az))
        return self.state()

    def up(self, az: str) -> dict[str, str]:
        with self._lock:
            brokers = self.docker.brokers()
            if az not in brokers:
                raise Refused(f"no zone {az}")
            self.docker.start(brokers[az]["id"])
        return self.state()

    def _restore(self, az: str) -> None:
        try:
            if not self.docker.brokers()[az]["running"]:
                log.warning("zone %s back (time limit)", az)
                self.up(az)
        except Exception:
            log.exception("could not bring zone %s back", az)


def _daemon_timer(delay: float, action: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(delay, action)
    timer.daemon = True
    timer.start()
    return timer


def create_app(zones: Zones) -> Starlette:
    async def listing(_request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(zones.state))

    def action(name: str):
        async def endpoint(request: Request) -> Response:
            az = request.path_params["az"]
            try:
                return JSONResponse(await run_in_threadpool(getattr(zones, name), az))
            except Refused as refused:
                return JSONResponse({"error": str(refused)}, status_code=409)

        return endpoint

    return Starlette(routes=[
        Route("/zones", listing, methods=["GET"]),
        Route("/zones/{az}/down", action("down"), methods=["POST"]),
        Route("/zones/{az}/up", action("up"), methods=["POST"]),
    ])  # fmt: skip


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    uvicorn.run(create_app(Zones(DockerAPI())), host="0.0.0.0", port=PORT,  # noqa: S104
                log_level="warning")  # fmt: skip


if __name__ == "__main__":
    main()
