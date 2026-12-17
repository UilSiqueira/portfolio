"""The circuit breaker's state machine, on a fake clock."""

import httpx
import pytest
import stripe

from payments.breaker import Breakers, CircuitOpen, ProviderUnavailable


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def breakers(clock):
    return Breakers(threshold=3, cooldown=10.0, clock=clock)


def outage(breakers, provider="nfe", error=None):
    with breakers.guard(provider):
        raise error or ProviderUnavailable("503")


def ok(breakers, provider="nfe"):
    with breakers.guard(provider):
        pass


def test_opens_after_the_threshold_and_stops_calling(breakers):
    for _ in range(2):
        with pytest.raises(ProviderUnavailable):
            outage(breakers)
    with pytest.raises(CircuitOpen) as opened:  # the third outage opens it
        outage(breakers)
    assert isinstance(opened.value.__cause__, ProviderUnavailable)
    assert opened.value.retry_at == 110.0
    called = []
    with pytest.raises(CircuitOpen), breakers.guard("nfe"):
        called.append(True)
    assert not called  # open: the provider is not even called
    assert breakers.snapshot()["nfe"] == {"state": "open", "failures": 3, "opened": 1}


def test_a_success_resets_the_count(breakers):
    for _ in range(2):
        with pytest.raises(ProviderUnavailable):
            outage(breakers)
    ok(breakers)
    with pytest.raises(ProviderUnavailable):  # counting starts again
        outage(breakers)
    assert breakers["nfe"].state == "closed"


def test_half_open_lets_one_probe_through(breakers, clock):
    for _ in range(3):
        with pytest.raises((ProviderUnavailable, CircuitOpen)):
            outage(breakers)
    clock.now += 10.0
    probe = breakers["nfe"]
    probe.before()  # the probe is in flight...
    with pytest.raises(CircuitOpen) as waiting:  # ...everyone else waits a little
        ok(breakers)
    assert waiting.value.retry_at == pytest.approx(clock.now + 0.5)
    probe.success()
    ok(breakers)
    assert breakers["nfe"].state == "closed"


def test_a_failed_probe_reopens_at_once(breakers, clock):
    for _ in range(3):
        with pytest.raises((ProviderUnavailable, CircuitOpen)):
            outage(breakers)
    clock.now += 10.0
    with pytest.raises(CircuitOpen) as reopened:
        outage(breakers)  # one failure in half-open is enough
    assert reopened.value.retry_at == clock.now + 10.0
    assert breakers.snapshot()["nfe"]["opened"] == 2


@pytest.mark.parametrize("error", [
    httpx.ConnectTimeout("timeout"),
    stripe.APIConnectionError("connection reset"),
    stripe.APIError("internal error", http_status=500),
    stripe.RateLimitError("slow down", http_status=429),
])  # fmt: skip
def test_what_counts_as_an_outage(breakers, error):
    for _ in range(2):
        with pytest.raises(type(error)):
            outage(breakers, "stripe", error)
    assert breakers["stripe"].failures == 2


def test_a_refusal_is_not_an_outage(breakers):
    for _ in range(2):
        with pytest.raises(ProviderUnavailable):
            outage(breakers, "stripe")
    with pytest.raises(stripe.CardError), breakers.guard("stripe"):
        raise stripe.CardError("declined", "payment_method", "card_declined")
    assert breakers["stripe"].failures == 0  # the provider answered: it is up


def test_a_bug_here_says_nothing_about_the_provider(breakers, clock):
    for _ in range(3):
        with pytest.raises((ProviderUnavailable, CircuitOpen)):
            outage(breakers)
    clock.now += 10.0
    with pytest.raises(KeyError), breakers.guard("nfe"):
        raise KeyError("our own bug")
    assert breakers["nfe"].state == "half_open" and not breakers["nfe"].probing
    ok(breakers)  # the next call can still probe
    assert breakers["nfe"].state == "closed"


def test_providers_are_independent(breakers):
    for _ in range(3):
        with pytest.raises((ProviderUnavailable, CircuitOpen)):
            outage(breakers, "nfe")
    ok(breakers, "frete")
    assert breakers["nfe"].state == "open" and breakers["frete"].state == "closed"
