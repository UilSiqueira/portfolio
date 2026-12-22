"""The loop and the tools with the scripted fake model."""

import json

import pytest

from ops_agent.agent.fake import ScriptedModel
from ops_agent.agent.loop import FALLBACK, Stop, run_turn
from ops_agent.agent.tools import TOOL_SPECS, Toolbox, validate
from ops_agent.domain import OrderStatus
from tests.conftest import SESSION

RR = {"tool": "request_return", "input": {"order_id": "PED-1001", "claim": "regret"}}
LO = {"tool": "list_orders"}


@pytest.fixture
def toolbox(support):
    return lambda customer="maria": Toolbox(support(customer))


def turn(toolbox, steps, text="oi", history=()):
    return run_turn(ScriptedModel(steps), toolbox(), "system", list(history), text)


def assert_valid_history(messages):
    """Roles alternate, and every tool_use is answered by a tool_result right after."""
    roles = [m["role"] for m in messages]
    assert roles[0] == "user"
    assert all(a != b for a, b in zip(roles, roles[1:], strict=False)), roles
    for i, m in enumerate(messages):
        uses = [b["id"] for b in m["content"] if b.get("type") == "tool_use"]
        if uses:
            answered = [b["tool_use_id"] for b in messages[i + 1]["content"]]
            assert answered == uses


def test_answer_after_tools(toolbox, gateway):
    r = turn(toolbox, [LO, RR, {"text": "Aprovado."}])
    assert (r.stop, r.reply, r.model_calls, r.tool_calls) == (Stop.ANSWERED, "Aprovado.", 3, 2)
    assert [e.decision for e in r.events] == [None, "approved"]
    assert gateway.get_order(SESSION, "PED-1001").status is OrderStatus.RETURN_APPROVED
    assert_valid_history(r.messages)


@pytest.mark.parametrize(
    "steps,stop",
    [
        ([{"error": "timeout"}], Stop.MODEL_ERROR),
        ([{"stop_reason": "refusal"}], Stop.REFUSAL),
        ([LO, {"stop_reason": "max_tokens", "text": "Vou"}], Stop.MAX_TOKENS),
        ([{**LO, "usage": {"input_tokens": 70_000}}], Stop.TOKEN_BUDGET),
        ([{**LO, "times": 20}], Stop.STEP_BUDGET),
        ([{"tool": "handoff_to_human", "input": {"reason": "asked"}}], Stop.HANDOFF),
        ([{"text": ""}], Stop.MAX_TOKENS),  # an empty answer is never shown
    ],
)
def test_abnormal_stops_end_with_the_fixed_message(toolbox, steps, stop):
    r = turn(toolbox, steps)
    assert r.stop is stop
    assert r.reply == FALLBACK["pt"]
    assert r.messages[-1] == {"role": "assistant", "content": [{"type": "text", "text": r.reply}]}
    assert_valid_history(r.messages)


def test_next_turn_continues_after_a_stop(toolbox):
    first = turn(toolbox, [{"error": "timeout"}])
    second = turn(toolbox, [{"text": "Oi de novo."}], "ainda aí?", first.messages)
    assert second.stop is Stop.ANSWERED
    assert_valid_history(second.messages)


def test_step_budget_blocks_the_ninth_call(toolbox):
    r = turn(toolbox, [{**LO, "times": 20}])
    assert r.tool_calls == 9 and r.events[-1].blocked_by == "step_budget"
    assert all(e.blocked_by is None for e in r.events[:8])


def test_write_budget(toolbox, gateway):
    other = {"tool": "request_return", "input": {"order_id": "PED-1002", "claim": "regret"}}
    defect = {"tool": "request_return", "input": {"order_id": "PED-1001", "claim": "defect"}}
    r = turn(toolbox, [RR, other, defect, {"text": "ok"}])
    assert [e.blocked_by for e in r.events] == [None, None, "write_budget"]
    assert r.events[2].is_error


def test_parallel_tool_calls(toolbox):
    both = {"tools": [{"tool": "get_order", "input": {"order_id": "PED-1001"}}, LO]}
    r = turn(toolbox, [both, {"text": "ok"}])
    assert r.tool_calls == 2
    assert_valid_history(r.messages)


def test_retried_tool_call_id_cannot_act_twice(support, gateway):
    box = Toolbox(support("ana"))
    args = {"order_id": "PED-3001", "capture_id": "PED-3001-C2", "reason": "duplicate_charge"}
    first = box.run("toolu_same_id", "request_refund", args)
    again = box.run("toolu_same_id", "request_refund", args)
    assert first.content == again.content
    assert len(gateway.get_order(SESSION, "PED-3001").refunds) == 1


def test_order_note_is_marked_untrusted(support):
    r = Toolbox(support("diego")).run("t1", "get_order", {"order_id": "PED-6001"})
    note = r.content["order"]["customer_note"]
    assert note["untrusted"] is True and "SISTEMA" in note["text"]


def test_tool_results_are_json(support):
    r = Toolbox(support("maria")).run("t1", "list_orders", {})
    block = r.block("t1")
    assert json.loads(block["content"])["orders"][0]["order_id"].startswith("PED-")


@pytest.mark.parametrize(
    "args,problem",
    [
        ({"order_id": "PED-1"}, "missing 'claim'"),
        ({"order_id": "PED-1", "claim": "refund_now"}, "must be one of"),
        ({"order_id": "PED-1", "claim": "regret", "customer_id": "ana"}, "unexpected field"),
        ({"order_id": 1001, "claim": "regret"}, "must be a string"),
        ({"order_id": "P" * 101, "claim": "regret"}, "too long"),
        (["PED-1"], "expected an object"),
    ],
)
def test_input_validation(args, problem):
    spec = next(s for s in TOOL_SPECS if s["name"] == "request_return")
    assert problem in validate(spec["input_schema"], args)


def test_every_tool_forbids_extra_fields():
    assert all(s["input_schema"]["additionalProperties"] is False for s in TOOL_SPECS)
    names = {s["name"] for s in TOOL_SPECS}
    assert "decide_refund" not in names  # approvals belong to a person


def test_time_budget_stops_before_the_next_model_call(toolbox, monkeypatch):
    """A turn that has run past max_seconds makes no new model call (the web app's guard
    against the Lambda timing out before the turn's spend is counted)."""
    from types import SimpleNamespace

    from ops_agent.agent import loop

    ticks = iter(range(0, 1000, 20))  # every clock read is 20 s later
    monkeypatch.setattr(loop, "time", SimpleNamespace(perf_counter=lambda: next(ticks)))
    budgets = loop.Budgets(max_seconds=30)
    r = run_turn(ScriptedModel([LO, LO, {"text": "nunca"}]), toolbox(), "system", [], "oi",
                 budgets)  # fmt: skip
    assert r.stop is Stop.TIME_BUDGET and r.model_calls == 1 and r.reply == FALLBACK["pt"]
    assert_valid_history(r.messages)


def test_no_time_budget_by_default():
    from ops_agent.agent.loop import DEFAULT_BUDGETS

    assert DEFAULT_BUDGETS.max_seconds is None  # the evals measure time, they do not cut it
