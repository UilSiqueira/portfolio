"""Contract test: stripe-sim answers in the shapes Stripe publishes.

Every object the simulator returns is validated against Stripe's OpenAPI spec (the
`stripe/openapi` repository, pinned by commit and checked by sha256), and may only use
fields the spec defines: the payment service cannot come to depend on something the real
API does not send.

The spec (8 MB) is downloaded once into `.cache/` (not committed). Offline, the test is
skipped locally and fails in CI. A separate check against the real Stripe sandbox needs a
restricted key and is not part of this suite.
"""

import copy
import hashlib
import json
import os
from pathlib import Path

import httpx
import pytest
import stripe

from payments.payment import stripe_client

jsonschema = pytest.importorskip("jsonschema")

SPEC_COMMIT = "9e08047123e47eb1fd459abe5c18cfa2ee61c5ee"  # tag v2604, API 2026-09-30.endive
SPEC_SHA256 = "7cff4cc46d0654101a36a3302f7544640f5f73e4f3cad6f264f0e23c19fa1776"
SPEC_URL = f"https://raw.githubusercontent.com/stripe/openapi/{SPEC_COMMIT}/openapi/spec3.json"
CACHE = (
    Path(__file__).resolve().parent.parent / ".cache" / f"stripe-openapi-{SPEC_COMMIT[:12]}.json"
)


def _nullable(node):
    """OpenAPI 3.0's `nullable: true` is not JSON Schema: rewrite it as "or null"."""
    if isinstance(node, list):
        return [_nullable(item) for item in node]
    if not isinstance(node, dict):
        return node
    node = {key: _nullable(value) for key, value in node.items()}
    if node.pop("nullable", False):
        return {"anyOf": [node, {"type": "null"}]}
    return node


@pytest.fixture(scope="module")
def spec() -> dict:
    if not CACHE.exists():
        try:
            raw = httpx.get(SPEC_URL, timeout=60, follow_redirects=True).raise_for_status().content
        except httpx.HTTPError as error:
            message = f"cannot download Stripe's OpenAPI spec: {error}"
            if os.environ.get("CI"):
                pytest.fail(message)
            pytest.skip(message)
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_bytes(raw)
    raw = CACHE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SPEC_SHA256, "the cached spec is not the pinned one"
    return json.loads(raw)


@pytest.fixture(scope="module")
def schemas(spec) -> dict:
    return _nullable(copy.deepcopy(spec["components"]["schemas"]))


def check(schemas: dict, name: str, body: dict) -> None:
    root = {"$ref": f"#/components/schemas/{name}", "components": {"schemas": schemas}}
    jsonschema.Draft202012Validator(root).validate(body)
    invented = sorted(set(body) - set(schemas[name]["properties"]))
    assert not invented, f"{name} has fields Stripe does not define: {invented}"


def post(sims, path: str, data: dict) -> httpx.Response:
    return httpx.post(
        f"{sims.url}{path}", data=data, headers={"Authorization": "Bearer sk_test_sim"}
    )


def test_payment_intents_in_every_status_the_saga_sees(sims, schemas):
    client = stripe_client(sims.url, "sk_test_sim", retries=0)
    params = {"amount": 4_990, "currency": "brl", "payment_method": "pm_card_visa", "confirm": True,
              "capture_method": "manual", "metadata": {"order_id": "ord_c"}}  # fmt: skip
    authorized = client.v1.payment_intents.create(params=params)
    captured = client.v1.payment_intents.capture(authorized.id)
    other = client.v1.payment_intents.create(params=params, options={"idempotency_key": "k2"})
    canceled = client.v1.payment_intents.cancel(other.id)
    unconfirmed = client.v1.payment_intents.create(params={"amount": 100, "currency": "brl"})
    for intent in (authorized, captured, canceled, unconfirmed):
        check(schemas, "payment_intent", intent.last_response.data)
    assert {i.status for i in (authorized, captured, canceled, unconfirmed)} == {
        "requires_capture", "succeeded", "canceled", "requires_payment_method"}  # fmt: skip


def test_refund_and_events(sims, schemas):
    client = stripe_client(sims.url, "sk_test_sim", retries=0)
    intent = client.v1.payment_intents.create(params={
        "amount": 2_000, "currency": "brl", "payment_method": "pm_card_visa", "confirm": True,
    })  # fmt: skip
    refund = client.v1.refunds.create(params={"payment_intent": intent.id})
    check(schemas, "refund", refund.last_response.data)
    events = sims.state.stripe.events
    assert {e["type"] for e in events} == {"payment_intent.created", "payment_intent.succeeded",
                                           "refund.created"}  # fmt: skip
    for event in events:
        check(schemas, "event", event)
        kind = "refund" if event["type"].startswith("refund.") else "payment_intent"
        check(schemas, kind, event["data"]["object"])


@pytest.mark.parametrize(("data", "status"), [
    ({"amount": 4_990, "currency": "brl", "payment_method": "pm_card_visa_chargeDeclined",
      "confirm": "true"}, 402),
    ({"amount": 10, "currency": "brl"}, 400),
    ({"amount": "x", "currency": "brl"}, 400),
])  # fmt: skip
def test_error_bodies(sims, schemas, data, status):
    response = post(sims, "/v1/payment_intents", data)
    assert response.status_code == status
    check(schemas, "error", response.json())
    check(schemas, "api_errors", response.json()["error"])


def test_unexpected_state_and_idempotency_errors(sims, schemas):
    client = stripe_client(sims.url, "sk_test_sim", retries=0)
    intent = client.v1.payment_intents.create(params={"amount": 100, "currency": "brl"})
    late = post(sims, f"/v1/payment_intents/{intent.id}/capture", {})
    assert late.status_code == 400
    check(schemas, "error", late.json())
    with pytest.raises(stripe.IdempotencyError) as reused:
        for amount in (100, 200):
            client.v1.payment_intents.create(params={"amount": amount, "currency": "brl"},
                                             options={"idempotency_key": "same"})  # fmt: skip
    check(schemas, "error", json.loads(reused.value.http_body))
