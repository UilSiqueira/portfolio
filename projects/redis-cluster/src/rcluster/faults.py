"""The fault buttons of the storm, kept away from everything else.

Breaking a node needs the Docker socket, which is root on the machine. So only this small
service holds it, in its own container, and it can do three things to the Valkey nodes of
this compose project (containers with a `node` label): kill one, cut one off the cluster
bus (a network partition: clients still reach it), or kill every node of one AZ. One
fault at a time: it acts only while every node is running and on the bus. It puts
everything back by itself after `RESTORE_AFTER` seconds, so a visitor cannot leave the
cluster broken.

Putting nodes back is all it does: which node is primary afterwards is the cluster's
business, and the storm's (`chaos.rebalance`, over Redis).

    python -m rcluster.faults        # in compose: service "faults", no published port

    GET  /nodes                      {"a1": {"az", "addr", "state": "up"|"down"|"isolated"}}
    POST /nodes/{node}/kill          409 unless every node is up
    POST /nodes/{node}/isolate       409 unless every node is up
    POST /zones/{az}/down            409 unless every node is up
    POST /restore                    every node running and back on the bus

The socket is spoken to with the standard library (HTTP over a unix socket): no Docker
SDK, nothing more to trust.
"""

import http.client
import json
import logging
import os
import re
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
PROJECT = os.environ.get("FAULTS_PROJECT", "rcluster")  # compose project name
BUS = f"{PROJECT}_bus"
PORT = int(os.environ.get("FAULTS_PORT", "8091"))
RESTORE_AFTER = float(os.environ.get("FAULTS_RESTORE_AFTER", "60"))
NODE = re.compile(r"[a-z][0-9]")  # a1 .. c2: goes into nothing but a lookup
ZONE = re.compile(r"az-[a-z]")
log = logging.getLogger(__name__)


class Refused(Exception):
    """Not allowed now: unknown node or zone, or a fault is already on."""


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float = 10.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


@dataclass(frozen=True)
class Node:
    name: str  # a1, from the `node` label
    id: str  # the container
    az: str
    addr: str  # what clients use (label `addr`)
    bus_ip: str  # its address on the bus (label `bus_ip`): where it reconnects
    running: bool
    on_bus: bool

    @property
    def state(self) -> str:
        return "down" if not self.running else "up" if self.on_bus else "isolated"


class DockerAPI:
    """The five Docker Engine calls this service needs."""

    def __init__(self, path: str = SOCKET, project: str = PROJECT, bus: str = BUS) -> None:
        self.path, self.project, self.bus = path, project, bus

    def _call(self, method: str, url: str, body: dict | None = None) -> tuple[int, bytes]:
        connection = _UnixConnection(self.path)
        try:
            payload = json.dumps(body).encode() if body is not None else None
            headers = {"Content-Type": "application/json"} if payload else {}
            connection.request(method, url, body=payload, headers=headers)
            answer = connection.getresponse()
            return answer.status, answer.read()
        finally:
            connection.close()

    def nodes(self) -> dict[str, Node]:
        filters = json.dumps({"label": ["node", f"com.docker.compose.project={self.project}"]})
        status, body = self._call("GET", "/containers/json?all=1&filters="
                                  + urllib.parse.quote(filters))  # fmt: skip
        if status != 200:
            raise RuntimeError(f"docker: {status} {body[:200]!r}")
        found = {}
        for c in json.loads(body):
            labels = c["Labels"]
            found[labels["node"]] = Node(
                labels["node"], c["Id"], labels["az"], labels["addr"], labels["bus_ip"],
                running=c["State"] == "running",
                on_bus=self.bus in (c.get("NetworkSettings") or {}).get("Networks", {}),
            )  # fmt: skip
        return found

    def kill(self, container: str) -> None:
        status, body = self._call("POST", f"/containers/{container}/kill")
        if status not in (204, 409):  # 409: not running already
            raise RuntimeError(f"docker kill: {status} {body[:200]!r}")

    def start(self, container: str) -> None:
        status, body = self._call("POST", f"/containers/{container}/start")
        if status not in (204, 304):  # 304: already running
            raise RuntimeError(f"docker start: {status} {body[:200]!r}")

    def disconnect(self, container: str) -> None:
        status, body = self._call("POST", f"/networks/{self.bus}/disconnect",
                                  {"Container": container, "Force": True})  # fmt: skip
        if status != 200:
            raise RuntimeError(f"docker network disconnect: {status} {body[:200]!r}")

    def connect(self, container: str, ip: str) -> None:
        endpoint = {"IPAMConfig": {"IPv4Address": ip}}
        status, body = self._call("POST", f"/networks/{self.bus}/connect",
                                  {"Container": container, "EndpointConfig": endpoint})  # fmt: skip
        if status not in (200, 403):  # 403: already connected
            raise RuntimeError(f"docker network connect: {status} {body[:200]!r}")


@dataclass
class Faults:
    docker: DockerAPI
    restore_after: float = RESTORE_AFTER
    timer: Callable[[float, Callable[[], None]], object] = field(
        default=lambda delay, action: _daemon_timer(delay, action)
    )
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _generation: int = 0  # a restore cancels the timers of earlier faults

    def nodes(self) -> dict[str, dict]:
        return {n.name: {"az": n.az, "addr": n.addr, "state": n.state}
                for n in sorted(self.docker.nodes().values(), key=lambda n: n.name)}  # fmt: skip

    def kill(self, node: str) -> dict[str, dict]:
        return self._fault(f"kill {node}", lambda nodes: [self._node(nodes, node)], "kill")

    def isolate(self, node: str) -> dict[str, dict]:
        return self._fault(f"isolate {node}", lambda nodes: [self._node(nodes, node)], "isolate")

    def zone_down(self, az: str) -> dict[str, dict]:
        def targets(nodes: dict[str, Node]) -> list[Node]:
            found = [n for n in nodes.values() if n.az == az] if ZONE.fullmatch(az) else []
            if not found:
                raise Refused(f"no zone {az}")
            return found

        return self._fault(f"zone {az} down", targets, "kill")

    def restore(self) -> dict[str, dict]:
        with self._lock:
            self._generation += 1
            for n in self.docker.nodes().values():
                if not n.on_bus:
                    self.docker.connect(n.id, n.bus_ip)
                if not n.running:
                    self.docker.start(n.id)
        return self.nodes()

    def _fault(self, what: str, targets, action: str) -> dict[str, dict]:
        with self._lock:
            nodes = self.docker.nodes()
            chosen = targets(nodes)
            if any(n.state != "up" for n in nodes.values()):
                raise Refused("one fault at a time: wait until every node is up")
            for n in chosen:
                if action == "kill":
                    self.docker.kill(n.id)
                else:
                    self.docker.disconnect(n.id)
            for _ in range(50):  # kill returns once the signal is sent, not once it stopped
                now = self.docker.nodes()
                if all(now[n.name].state != "up" for n in chosen):
                    break
                time.sleep(0.1)
            self._generation += 1
            generation = self._generation
            log.warning("%s; everything back by itself in %.0f s", what, self.restore_after)
            self.timer(self.restore_after, lambda: self._restore_if(generation))
        return self.nodes()

    def _restore_if(self, generation: int) -> None:
        if generation != self._generation:
            return  # restored, and maybe broken again, since
        try:
            log.warning("time limit: putting every node back")
            self.restore()
        except Exception:
            log.exception("could not put the nodes back")

    @staticmethod
    def _node(nodes: dict[str, Node], name: str) -> Node:
        if not NODE.fullmatch(name) or name not in nodes:
            raise Refused(f"no node {name}")
        return nodes[name]


def _daemon_timer(delay: float, action: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(delay, action)
    timer.daemon = True
    timer.start()
    return timer


def create_app(faults: Faults) -> Starlette:
    def endpoint(method: str, param: str | None = None):
        async def handle(request: Request) -> Response:
            args = [request.path_params[param]] if param else []
            try:
                return JSONResponse(await run_in_threadpool(getattr(faults, method), *args))
            except Refused as refused:
                return JSONResponse({"error": str(refused)}, status_code=409)

        return handle

    return Starlette(routes=[
        Route("/nodes", endpoint("nodes"), methods=["GET"]),
        Route("/nodes/{node}/kill", endpoint("kill", "node"), methods=["POST"]),
        Route("/nodes/{node}/isolate", endpoint("isolate", "node"), methods=["POST"]),
        Route("/zones/{az}/down", endpoint("zone_down", "az"), methods=["POST"]),
        Route("/restore", endpoint("restore"), methods=["POST"]),
    ])  # fmt: skip


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    uvicorn.run(create_app(Faults(DockerAPI())), host="0.0.0.0", port=PORT,  # noqa: S104
                log_level="warning")  # fmt: skip


if __name__ == "__main__":
    main()
