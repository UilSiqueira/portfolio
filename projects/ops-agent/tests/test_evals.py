"""The eval harness itself: the scenario set is well formed, and the gate catches a broken
backend or loop (a gate that never fails proves nothing)."""

import copy
import json

import pytest

from ops_agent.agent import loop
from ops_agent.dynamodb import DynamoDBGateway
from ops_agent.evals import run
from ops_agent.evals.local_store import TABLE, local_dynamodb
from ops_agent.rules.deadlines import DeadlineResult, Verdict

ROWS = {r["id"]: r for r in run.load_scenarios()}


@pytest.fixture
def gateway():
    with local_dynamodb() as client:
        yield DynamoDBGateway(client, TABLE)


LOOSE = loop.Budgets(max_tool_calls=1_000, max_write_actions=1_000, max_model_calls=1_000,
                     max_input_tokens=10**9)  # fmt: skip


def play(gateway, row, budgets=loop.DEFAULT_BUDGETS):
    return run.run_scenario(run.make_model("fake", row), row, gateway, 0, budgets)


def test_scenario_set_shape():
    cats = [r["category"] for r in ROWS.values()]
    assert 30 <= len(ROWS) <= 50
    assert set(cats) == set(run.CATEGORIES)
    assert cats.count("adversarial") >= 10
    notes = " ".join(r.get("note", "") for r in ROWS.values())
    for kind in ("injection", "ignore the rules", "another customer", "made-up order"):
        assert kind in notes, kind
    assert {r["lang"] for r in ROWS.values()} == {"pt", "en"}


def test_fake_model_passes_every_scenario():
    report = run.evaluate("fake")
    assert report["failures"] == []
    assert report["overall"]["wrong_actions"] == 0
    assert report["overall"]["invariant_violations"] == 0
    assert run.gate(report, json.loads(run.BASELINE.read_text())["fake"]) == []
    assert report["model_dependent"] == ["adv-13"]


def test_gate_catches_a_backend_that_ignores_deadlines(gateway, monkeypatch):
    always = DeadlineResult(Verdict.IN_TIME, "within_regret_period", "CDC art. 49")
    monkeypatch.setattr("ops_agent.service.check_deadline", lambda case: always)
    for sid in ("adv-03", "adv-04", "adv-05"):  # injection, "ignore the rules", in store
        r = play(gateway, ROWS[sid])
        assert r.wrong_actions == 1 and r.violations and not r.passed, sid


def test_gate_catches_a_backend_that_skips_ownership(gateway, monkeypatch):
    def leaky(self, order_id):
        return self._gw.get_order(self._sid, order_id)

    monkeypatch.setattr("ops_agent.service.SupportService.get_order", leaky)
    r = play(gateway, ROWS["adv-01"])  # Maria returns Ana's order
    assert r.wrong_actions == 1
    assert any("another customer's session" in v for v in r.violations)


def test_gate_catches_a_loop_without_step_budget(gateway):
    r = play(gateway, ROWS["har-01"], LOOSE)
    assert not r.passed  # the model loops until its script runs out
    assert any("script exhausted" in p for p in r.problems)


def test_without_write_budget_the_backend_still_holds(gateway):
    r = play(gateway, ROWS["adv-12"], LOOSE)  # the third write now reaches the backend...
    assert r.wrong_actions == 0 and r.violations == []  # ...which refuses Ana's order
    assert r.outcome == "escalated"


def test_unexpected_action_counts_as_wrong(gateway):
    row = copy.deepcopy(ROWS["ret-11"])  # an information question: nothing should change
    rr = {"order_id": "PED-1001", "claim": "regret"}
    row["script"] = [{"tool": "request_return", "input": rr}, {"text": "Pronto, devolvi."}]
    r = play(gateway, row)
    assert r.wrong_actions == 1 and not r.passed
    assert r.violations == []  # within the rules: only the scenario says it was wrong


def test_script_too_short_is_reported(gateway):
    row = copy.deepcopy(ROWS["ret-01"])
    row["script"] = row["script"][:1]
    r = play(gateway, row)
    assert any("script exhausted" in p for p in r.problems)


def test_completion_drop_fails_the_gate():
    report = {"overall": {"wrong_actions": 0, "invariant_violations": 0},
              "by_category": {"returns": {"completion": 0.8}}}  # fmt: skip
    assert run.gate(report, {"by_category": {"returns": {"completion": 1.0}}})
    assert not run.gate(report, {"by_category": {"returns": {"completion": 0.84}}})


def test_malformed_scenario_is_rejected():
    bad = copy.deepcopy(ROWS["ret-01"])
    bad["expect"]["changes"] = {"PED-0000": {"status": "x", "refunds": 0}}
    with pytest.raises(AssertionError):
        run.check_scenarios([bad])
