import os
import uuid

import pytest


def _missing(what: str, why: str) -> None:
    """Skip a test whose service is not running, except in CI, where it fails."""
    message = f"{what} not running ({why}): `make up`"
    if os.environ.get("CI"):
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture(scope="session")
def formed():
    """The compose cluster, formed by `make up`."""
    from rcluster import bootstrap

    try:
        ok, why = bootstrap.formed(), "not formed"
    except Exception as error:
        ok, why = False, repr(error)
    if not ok:
        _missing("cluster", why)
    return True


@pytest.fixture
def rc(formed):
    """A cluster client, and a key prefix for one test; its keys are deleted afterwards."""
    from rcluster.client import cluster

    client = cluster()
    prefix = f"t{uuid.uuid4().hex[:8]}:"
    client.prefix = prefix  # type: ignore[attr-defined]
    yield client
    for node in client.get_primaries():
        conn = client.get_redis_connection(node)
        keys = list(conn.scan_iter(match=f"*{prefix}*", count=1000))
        for key in keys:
            conn.delete(key)
    client.close()


PRODUCTS = 1000


@pytest.fixture(scope="session")
def database():
    """The catalog's Postgres (compose), with products 1..1000."""
    from rcluster.catalog import Catalog

    try:
        catalog = Catalog(delay=0)
    except Exception as error:
        _missing("postgres", repr(error))
    catalog.seed(PRODUCTS)
    catalog.close()
    return True


@pytest.fixture
def catalog(database):
    """A catalog whose reads take 50 ms and are counted from zero."""
    from rcluster.catalog import Catalog

    catalog = Catalog(delay=0.05, size=60)
    yield catalog
    catalog.close()


@pytest.fixture
def serve():
    """`serve(app)`: the ASGI app on a free local port, in a thread (uvicorn, as in
    production); returns an httpx client for it. Stopped after the test."""
    import socket
    import threading
    import time

    import httpx
    import uvicorn

    servers = []

    def start(app) -> httpx.Client:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                               log_level="warning"))  # fmt: skip
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline and thread.is_alive(), "server did not start"
            time.sleep(0.02)
        servers.append((server, thread))
        return httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10)

    yield start
    for server, thread in servers:
        server.should_exit = True
        thread.join(10)
