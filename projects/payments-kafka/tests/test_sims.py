"""The simulators behave like the providers they stand for. stripe-sim is driven through
the official Stripe SDK, the way the payment service uses it."""

import json
import time

import httpx
import pytest
import stripe

from payments.payment import stripe_client
from payments.serving import Background
from sims.app import create_app
from sims.nfe import check_digit, valid_key
from sims.webhooks import sign

SECRET = "whsec_tests_only"


def intent_params(method: str = "pm_card_visa", amount: int = 4_990, **extra) -> dict:
    return {"amount": amount, "currency": "brl", "payment_method": method, "confirm": True,
            "capture_method": "manual", "metadata": {"order_id": "ord_t"}, **extra}  # fmt: skip


@pytest.fixture
def client(sims) -> stripe.StripeClient:
    return stripe_client(sims.url, "sk_test_sim", timeout=2.0, retries=0)


def fault(sims, target: str, mode: str, count: int | None = None, seconds: float = 0) -> None:
    body = {"target": target, "mode": mode, "count": count, "seconds": seconds}
    httpx.post(f"{sims.url}/_sim/faults", json=body).raise_for_status()


# stripe-sim


def test_authorize_then_capture_then_refund(client):
    intent = client.v1.payment_intents.create(
        params=intent_params(), options={"idempotency_key": "ord_t:authorize_payment"}
    )
    assert (intent.status, intent.amount_capturable, intent.amount_received) == (
        "requires_capture", 4_990, 0)  # fmt: skip
    captured = client.v1.payment_intents.capture(intent.id)
    assert (captured.status, captured.amount_received) == ("succeeded", 4_990)
    with pytest.raises(stripe.InvalidRequestError) as twice:
        client.v1.payment_intents.capture(intent.id)
    assert twice.value.code == "payment_intent_unexpected_state"
    with pytest.raises(stripe.InvalidRequestError):
        client.v1.payment_intents.cancel(intent.id)  # a captured payment is refunded instead
    refund = client.v1.refunds.create(params={"payment_intent": intent.id, "amount": 1_000})
    assert (refund.status, refund.amount) == ("succeeded", 1_000)
    with pytest.raises(stripe.InvalidRequestError) as too_much:
        client.v1.refunds.create(params={"payment_intent": intent.id, "amount": 4_000})
    assert too_much.value.code == "amount_too_large"


def test_cancel_releases_an_authorization(client):
    intent = client.v1.payment_intents.create(params=intent_params())
    canceled = client.v1.payment_intents.cancel(
        intent.id, params={"cancellation_reason": "abandoned"}
    )
    assert (canceled.status, canceled.amount_capturable) == ("canceled", 0)
    with pytest.raises(stripe.InvalidRequestError) as late:
        client.v1.payment_intents.capture(intent.id)
    assert late.value.code == "payment_intent_unexpected_state"


def test_the_same_idempotency_key_replays_the_first_answer(client, sims):
    options = {"idempotency_key": "ord_t:authorize_payment"}
    first = client.v1.payment_intents.create(params=intent_params(), options=options)
    again = client.v1.payment_intents.create(params=intent_params(), options=options)
    assert again.id == first.id
    assert again.last_response.headers["idempotent-replayed"] == "true"
    with pytest.raises(stripe.IdempotencyError):
        client.v1.payment_intents.create(params=intent_params(amount=9_999), options=options)
    assert sims.state.stripe.stats()["payment_intents"] == 1


def test_a_request_that_fails_validation_saves_nothing(client):
    options = {"idempotency_key": "ord_t:authorize_payment"}
    with pytest.raises(stripe.InvalidRequestError) as small:
        client.v1.payment_intents.create(params=intent_params(amount=10), options=options)
    assert small.value.code == "amount_too_small"
    intent = client.v1.payment_intents.create(params=intent_params(), options=options)
    assert intent.status == "requires_capture"


@pytest.mark.parametrize(("method", "code", "decline"), [
    ("pm_card_visa_chargeDeclined", "card_declined", "generic_decline"),
    ("pm_card_visa_chargeDeclinedInsufficientFunds", "card_declined", "insufficient_funds"),
    ("pm_card_chargeDeclinedExpiredCard", "expired_card", None),
])  # fmt: skip
def test_declining_test_cards(client, sims, method, code, decline):
    options = {"idempotency_key": f"ord_t:{method}"}
    for _ in range(2):  # the decline is saved: the same key gets it again, no new intent
        with pytest.raises(stripe.CardError) as declined:
            client.v1.payment_intents.create(params=intent_params(method), options=options)
        assert declined.value.http_status == 402
        assert (declined.value.code, declined.value.error.decline_code) == (code, decline)
        assert declined.value.error.payment_intent.status == "requires_payment_method"
    assert sims.state.stripe.stats()["payment_intents"] == 1


def test_unknown_payment_method_and_intent(client):
    with pytest.raises(stripe.InvalidRequestError) as method:
        client.v1.payment_intents.create(params=intent_params("pm_does_not_exist"))
    assert method.value.code == "resource_missing"
    with pytest.raises(stripe.InvalidRequestError) as intent:
        client.v1.payment_intents.retrieve("pi_missing")
    assert (intent.value.http_status, intent.value.code) == (404, "resource_missing")


def test_a_missing_key_is_refused(sims):
    response = httpx.post(f"{sims.url}/v1/payment_intents", data={"amount": 100})
    assert response.status_code == 401


@pytest.mark.parametrize(("mode", "error"), [
    ("down", stripe.APIError), ("error", stripe.APIError), ("rate_limit", stripe.RateLimitError),
])  # fmt: skip
def test_faults_before_the_request_change_nothing(client, sims, mode, error):
    fault(sims, "stripe", mode, count=1)
    with pytest.raises(error):
        client.v1.payment_intents.create(params=intent_params())
    assert sims.state.stripe.stats()["payment_intents"] == 0
    assert client.v1.payment_intents.create(params=intent_params()).status == "requires_capture"


def test_a_lost_response_is_recovered_by_the_same_key(client, sims):
    """The provider acted, the answer never arrived: only the idempotency key prevents a
    second authorization."""
    options = {"idempotency_key": "ord_t:authorize_payment"}
    fault(sims, "stripe", "lost_response", count=1)
    with pytest.raises(stripe.APIError):
        client.v1.payment_intents.create(params=intent_params(), options=options)
    assert sims.state.stripe.stats()["payment_intents"] == 1  # it did happen
    intent = client.v1.payment_intents.create(params=intent_params(), options=options)
    assert intent.status == "requires_capture"
    assert sims.state.stripe.stats()["payment_intents"] == 1


def test_a_slow_provider_trips_the_client_timeout(sims):
    fault(sims, "stripe", "slow", count=1, seconds=1.5)
    hurried = stripe_client(sims.url, "sk_test_sim", timeout=0.5, retries=0)
    with pytest.raises(stripe.APIConnectionError):
        hurried.v1.payment_intents.create(params=intent_params())


def test_fault_control_validates_its_input(sims):
    bad = {"target": "stripe", "mode": "explode"}
    assert httpx.post(f"{sims.url}/_sim/faults", json=bad).status_code == 400
    assert httpx.post(f"{sims.url}/_sim/faults", json={**bad, "target": "x"}).status_code == 400
    fault(sims, "nfe", "down")
    assert httpx.delete(f"{sims.url}/_sim/faults").status_code == 204
    assert httpx.get(f"{sims.url}/_sim/stats").json()["faults"] == {}


# Webhooks


class Receiver:
    def __init__(self):
        from starlette.applications import Starlette
        from starlette.responses import Response
        from starlette.routing import Route

        self.bodies: list[tuple[str, str]] = []

        async def receive(request):
            self.bodies.append(
                ((await request.body()).decode(), request.headers["stripe-signature"])
            )
            return Response(status_code=200)

        self.server = Background(Starlette(routes=[Route("/", receive, methods=["POST"])])).start()

    def events(self) -> list[dict]:
        return [json.loads(body) for body, _ in self.bodies]


@pytest.fixture
def webhooked():
    receiver = Receiver()
    app = create_app(webhook_url=receiver.server.url + "/", webhook_secret=SECRET)
    server = Background(app).start()
    yield receiver, app.state.sims, stripe_client(server.url, "sk_test_sim", retries=0)
    server.stop()
    receiver.server.stop()


def wait_idle(state, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not state.webhooks.idle() and time.monotonic() < deadline:
        time.sleep(0.05)


def test_webhooks_are_signed_the_way_the_sdk_verifies(webhooked):
    receiver, state, client = webhooked
    intent = client.v1.payment_intents.create(params=intent_params())
    client.v1.payment_intents.capture(intent.id)
    wait_idle(state)
    types = [e["type"] for e in receiver.events()]
    assert types == ["payment_intent.created", "payment_intent.amount_capturable_updated",
                     "payment_intent.succeeded"]  # fmt: skip
    for body, signature in receiver.bodies:
        event = stripe.Webhook.construct_event(body, signature, SECRET)
        assert event.data.object.id == intent.id
    body, signature = receiver.bodies[0]
    with pytest.raises(stripe.SignatureVerificationError):
        stripe.Webhook.construct_event(body.replace("4990", "1"), signature, SECRET)
    with pytest.raises(stripe.SignatureVerificationError):
        stripe.Webhook.construct_event(body, sign(body, "whsec_someone_else"), SECRET)


def test_webhooks_duplicated_and_reordered_on_command(webhooked):
    receiver, state, client = webhooked
    state.webhooks.set_mode("duplicate")
    client.v1.payment_intents.create(params=intent_params())
    wait_idle(state)
    ids = [e["id"] for e in receiver.events()]
    assert len(ids) == 4 and len(set(ids)) == 2

    receiver.bodies.clear()
    state.webhooks.set_mode("reorder")
    intent = client.v1.payment_intents.create(params=intent_params())
    client.v1.payment_intents.capture(intent.id)
    wait_idle(state)
    assert [e["type"] for e in receiver.events()][0] == "payment_intent.succeeded"


# nfe-sim and frete-sim


def invoice(sims, order_id: str = "ord_n", amount: int = 4_990) -> httpx.Response:
    body = {
        "order_id": order_id,
        "amount_cents": amount,
        "items": [{"sku": "SKU-CASE", "quantity": 1}],
    }
    return httpx.post(f"{sims.url}/nfe/v1/invoices", json=body)


def test_an_invoice_has_a_valid_access_key_and_is_issued_once(sims):
    first = invoice(sims)
    assert first.status_code == 201
    key = first.json()["access_key"]
    assert valid_key(key) and key[20:22] == "55" and key[34] == "1"  # model 55, normal emission
    again = invoice(sims)
    assert again.status_code == 200 and again.headers["idempotent-replayed"] == "true"
    assert again.json() == first.json()
    assert invoice(sims, amount=1).status_code == 409  # same order, another amount
    assert sims.state.nfe.stats()["invoices"] == 1


def test_the_check_digit_catches_a_changed_digit():
    body = "35261200000000000000550010000000011" + "12345678"
    key = body + check_digit(body)
    assert valid_key(key)
    assert not valid_key(key[:43] + str((int(key[43]) + 1) % 10))
    assert not valid_key(key[:10] + str((int(key[10]) + 1) % 10) + key[11:])


def test_rejection_contingency_and_outage(sims):
    fault(sims, "nfe", "reject", count=1)
    assert invoice(sims, "ord_r").status_code == 422
    assert invoice(sims, "ord_r").status_code == 201  # nothing was issued: it can be redone
    fault(sims, "nfe", "contingency", count=1)
    contingency = invoice(sims, "ord_c").json()
    assert contingency["emission"] == "contingency" and contingency["protocol"] is None
    assert contingency["access_key"][34] == "6"
    fault(sims, "nfe", "down", count=1)
    assert invoice(sims, "ord_d").status_code == 503
    assert sims.state.nfe.stats() == {"invoices": 2, "rejected": 1, "contingency": 1}


def test_a_label_needs_an_invoice_and_is_created_once(sims):
    url = f"{sims.url}/frete/v1/labels"
    assert httpx.post(url, json={"order_id": "ord_l", "invoice_key": "1" * 44}).status_code == 422
    key = invoice(sims, "ord_l").json()["access_key"]
    first = httpx.post(url, json={"order_id": "ord_l", "invoice_key": key})
    again = httpx.post(url, json={"order_id": "ord_l", "invoice_key": key})
    assert first.status_code == 201 and again.json() == first.json()
    label = first.json()
    time.sleep(0.45)  # tracking advances one stage per 0.2 s in this fixture
    events = httpx.get(f"{url}/{label['id']}/tracking").json()["events"]
    assert [e["status"] for e in events][:3] == ["label_created", "posted", "in_transit"]
