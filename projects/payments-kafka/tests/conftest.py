"""A throwaway Postgres for the store tests (Testcontainers; needs Docker).

One container per test session; every test starts from empty tables and a fresh catalog.
"""

import re
import time
import uuid
from dataclasses import dataclass

import psycopg
import pytest

from payments import store

POSTGRES_IMAGE = (  # the same image and digest as compose.yaml
    "public.ecr.aws/docker/library/postgres:17.6-alpine"
    "@sha256:ef257d85f76e48da1c64832459b59fcaba1a4dac97bf5d7450c77753542eee94"
)
CATALOG = [  # sku, price in cents, units available
    ("SKU-PHONE", 199_900, 5),
    ("SKU-CASE", 4_990, 50),
    ("SKU-CABLE", 2_990, 2),
]


@pytest.fixture(scope="session")
def postgres_url():
    testcontainers = pytest.importorskip("testcontainers.postgres")
    try:
        container = testcontainers.PostgresContainer(POSTGRES_IMAGE, driver=None)
        container.start()
    except Exception as error:  # no Docker here: skip, do not fail
        pytest.skip(f"Postgres container unavailable: {type(error).__name__}")
    try:
        url = container.get_connection_url()
        with psycopg.connect(url) as conn:
            store.migrate(conn)
        yield url
    finally:
        container.stop()


@pytest.fixture
def conn(postgres_url):
    with psycopg.connect(postgres_url) as connection:
        with connection.transaction():
            connection.execute(
                "truncate orders, sagas, outbox, processed_messages, inventory, reservations,"
                " payments, stripe_intents, fulfillments, notices"
            )
            connection.cursor().executemany(
                "insert into inventory (sku, price_cents, available) values (%s, %s, %s)",
                CATALOG,
            )
        yield connection


KAFKA = "localhost:29092,localhost:29093,localhost:29094"  # compose.yaml


@pytest.fixture(scope="session")
def kafka_bootstrap():
    """The compose cluster (3 brokers, one per logical AZ). Start it with `make up`; the
    Kafka tests are skipped when it is not running, except in CI, where they fail."""
    import os

    from confluent_kafka.admin import AdminClient

    bootstrap = os.environ.get("PAYMENTS_KAFKA", KAFKA)
    try:
        brokers = AdminClient({"bootstrap.servers": bootstrap}).list_topics(timeout=5).brokers
    except Exception:
        brokers = {}
    if len(brokers) < 3:
        message = f"Kafka cluster not running ({len(brokers)} of 3 brokers): `make up`"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)
    _sweep(AdminClient({"bootstrap.servers": bootstrap}))
    return bootstrap


TEST_PREFIX = re.compile(r"^t[0-9a-f]{8}\.")


def _sweep(admin) -> None:
    """Remove what interrupted runs left behind: thousands of leftover partitions slow the
    brokers down (512 MB of heap each) until elections time out."""
    from payments import topics

    names = {TEST_PREFIX.match(t).group(0) for t in admin.list_topics(timeout=10).topics
             if TEST_PREFIX.match(t)}  # fmt: skip
    groups = {TEST_PREFIX.match(g.group_id).group(0)
              for g in admin.list_consumer_groups().result(10).valid
              if TEST_PREFIX.match(g.group_id)}  # fmt: skip
    for prefix in names | groups:
        topics.delete_prefixed(admin, prefix)


@pytest.fixture
def prefix(kafka_bootstrap):
    """A topic prefix for one test; its topics and consumer groups are deleted afterwards."""
    from confluent_kafka.admin import AdminClient

    from payments import topics

    name = f"t{uuid.uuid4().hex[:8]}."
    yield name
    topics.delete_prefixed(AdminClient({"bootstrap.servers": kafka_bootstrap}), name)


WEBHOOK_SECRET = "whsec_tests_only"


@pytest.fixture
def sims():
    """A fresh set of simulators (empty state, no faults) on a free port."""
    from payments.serving import Background
    from sims.app import create_app

    app = create_app(tracking_step_seconds=0.2)
    server = Background(app).start()
    server.state = app.state.sims
    yield server
    server.stop()


@dataclass
class Stack:
    api: str  # base URL of the orders API
    sims: str  # base URL of the simulators
    state: object  # the simulators' in-memory state (sims.app.Sims)
    services: dict

    def wait_for_webhooks(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while not self.state.webhooks.idle():
            if time.monotonic() > deadline:
                raise AssertionError("webhooks still pending")
            time.sleep(0.05)


@pytest.fixture
def stack(postgres_url, conn):
    """The orders API and the simulators, with stripe-sim's webhooks sent to the API, and
    the real payment, fulfillment and notice services pointed at the simulators."""
    from payments import api
    from payments.runtime import provider_services
    from payments.serving import Background
    from sims.app import create_app

    api_server = Background(api.create_app(postgres_url, WEBHOOK_SECRET)).start()
    app = create_app(webhook_url=f"{api_server.url}/webhooks/stripe", webhook_secret=WEBHOOK_SECRET)
    sims_server = Background(app).start()
    url = sims_server.url
    yield Stack(api_server.url, url, app.state.sims, provider_services(url, url, url, timeout=2.0))
    sims_server.stop()
    api_server.stop()
