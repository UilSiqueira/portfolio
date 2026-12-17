from datetime import UTC, datetime

import pytest

from ops_agent.dynamodb import DynamoDBGateway
from ops_agent.evals.local_store import local_dynamodb
from ops_agent.seed import seed_session
from ops_agent.service import BackofficeService, SessionContext, SupportService

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)  # Tuesday, noon in Brasília
TABLE = "ops-agent-test"
SESSION = "sess-test-0001"


class FixedClock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def client():
    with local_dynamodb(TABLE) as db:
        yield db


@pytest.fixture
def gateway(client):
    return DynamoDBGateway(client, TABLE)


@pytest.fixture
def clock():
    return FixedClock()


@pytest.fixture
def expires_at(gateway, clock):
    return seed_session(gateway, SESSION, clock())


@pytest.fixture
def support(gateway, clock, expires_at):
    """A factory: the support service as seen by one persona."""

    def make(customer_id: str) -> SupportService:
        return SupportService(gateway, SessionContext(SESSION, customer_id, expires_at), clock)

    return make


@pytest.fixture
def backoffice(gateway, clock, expires_at):
    return BackofficeService(gateway, SESSION, expires_at, "reviewer-1", clock)
