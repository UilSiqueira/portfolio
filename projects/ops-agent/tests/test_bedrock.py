"""The Bedrock adapter, without AWS: botocore's Stubber checks every request against the
Converse API's own schema and plays back the responses."""

import boto3
import pytest
from botocore.stub import ANY, Stubber

from ops_agent.agent.bedrock import (
    MODELS,
    BedrockModel,
    from_converse,
    to_converse,
    tool_spec,
)
from ops_agent.agent.loop import FALLBACK, Stop, run_turn
from ops_agent.agent.model import ModelError
from ops_agent.agent.tools import TOOL_SPECS, Toolbox
from ops_agent.domain import OrderStatus
from ops_agent.evals.pricing import PRICES
from tests.conftest import SESSION

ID1, ID2, ID9 = (f"tooluse_kXy12AbC0{n}" for n in (1, 2, 9))  # Bedrock-like ids
REASONING = {"reasoningText": {"text": "The customer wants a return.", "signature": "sig"}}


@pytest.fixture
def runtime():
    client = boto3.client(
        "bedrock-runtime", region_name="us-east-2",
        aws_access_key_id="test", aws_secret_access_key="test",  # never used: stubbed
    )  # fmt: skip
    with Stubber(client) as stub:
        client.stub = stub
        yield client
        stub.assert_no_pending_responses()


def answer(content, stop="end_turn", tokens=(100, 20)):
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": stop,
        "usage": {
            "inputTokens": tokens[0],
            "outputTokens": tokens[1],
            "totalTokens": sum(tokens),
        },  # fmt: skip
        "metrics": {"latencyMs": 300},
    }


def use(call_id, name, args):
    return {"toolUse": {"toolUseId": call_id, "name": name, "input": args}}


HISTORY = [
    {"role": "user", "content": [{"type": "text", "text": "Quero devolver o fone."}]},
    {"role": "assistant", "content": [
        {"type": "reasoning", "converse": REASONING},
        {"type": "text", "text": ""},
        {"type": "tool_use", "id": ID1, "name": "get_order", "input": {"order_id": "PED-1001"}},
    ]},
    {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": ID1, "content": '{"order_id": "PED-1001"}',
         "is_error": False},
    ]},
]  # fmt: skip


def test_the_history_becomes_converse_messages_without_reasoning_or_empty_text():
    assert to_converse(HISTORY) == [
        {"role": "user", "content": [{"text": "Quero devolver o fone."}]},
        {"role": "assistant", "content": [use(ID1, "get_order", {"order_id": "PED-1001"})]},
        {"role": "user", "content": [
            {"toolResult": {"toolUseId": ID1, "content": [{"text": '{"order_id": "PED-1001"}'}]}},
        ]},
    ]  # fmt: skip


def test_reasoning_goes_back_only_where_the_provider_needs_it():
    kept = to_converse(HISTORY, keep_reasoning=True)
    assert kept[1]["content"][0] == {"reasoningContent": REASONING}
    assert BedrockModel("x", "us.anthropic.claude-haiku-5-5").keeps_reasoning
    assert not BedrockModel.named("deepseek-v3.2").keeps_reasoning


def test_converse_content_becomes_loop_blocks():
    blocks = from_converse([{"reasoningContent": REASONING}, {"text": "Vou ver."},
                            use(ID9, "list_orders", {})])  # fmt: skip
    assert blocks == [
        {"type": "reasoning", "converse": REASONING},
        {"type": "text", "text": "Vou ver."},
        {"type": "tool_use", "id": ID9, "name": "list_orders", "input": {}},
    ]


def test_tool_specs_keep_their_schema():
    spec = tool_spec(TOOL_SPECS[1])["toolSpec"]
    assert spec["name"] == "get_order"
    assert spec["inputSchema"]["json"] == TOOL_SPECS[1]["input_schema"]


def test_every_model_has_a_price():
    assert set(MODELS) <= set(PRICES)


def test_a_reply_is_sent_and_read_in_the_converse_shape(runtime):
    expected = {
        "modelId": "openai.gpt-oss-120b-1:0",
        "system": [{"text": "system"}],
        "messages": [{"role": "user", "content": [{"text": "oi"}]}],
        "toolConfig": {"tools": [tool_spec(t) for t in TOOL_SPECS]},
        "inferenceConfig": {"maxTokens": 1024},
    }
    runtime.stub.add_response("converse", answer([use(ID1, "list_orders", {})], "tool_use"),
                              expected)  # fmt: skip
    model = BedrockModel.named("gpt-oss-120b", runtime)
    reply = model.reply("system", [{"role": "user", "content": [{"type": "text", "text": "oi"}]}],
                        TOOL_SPECS)  # fmt: skip
    assert reply.stop_reason == "tool_use"
    assert reply.content == [{"type": "tool_use", "id": ID1, "name": "list_orders", "input": {}}]
    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (100, 20)


@pytest.mark.parametrize("converse_stop, loop_stop", [
    ("guardrail_intervened", "refusal"), ("content_filtered", "refusal"),
    ("max_tokens", "max_tokens"), ("model_context_window_exceeded", "max_tokens"),
    ("stop_sequence", "end_turn"),
])  # fmt: skip
def test_stop_reasons_map_to_the_loops(runtime, converse_stop, loop_stop):
    runtime.stub.add_response("converse", answer([{"text": "…"}], converse_stop), {
        "modelId": ANY, "system": ANY, "messages": ANY, "toolConfig": ANY,
        "inferenceConfig": ANY,
    })  # fmt: skip
    reply = BedrockModel.named("qwen3-235b", runtime).reply(
        "s", [{"role": "user", "content": [{"type": "text", "text": "oi"}]}], TOOL_SPECS
    )
    assert reply.stop_reason == loop_stop


def test_a_refused_model_is_a_model_error(runtime):
    runtime.stub.add_client_error("converse", "AccessDeniedException",
                                  "openai.gpt-6-luna is not available for this account",
                                  expected_params={"modelId": "us.openai.gpt-6-luna",
                                                   "system": ANY, "messages": ANY,
                                                   "inferenceConfig": ANY})  # fmt: skip
    model = BedrockModel("gpt-6-luna", "us.openai.gpt-6-luna", runtime=runtime)
    with pytest.raises(ModelError, match="AccessDeniedException"):
        model.reply("s", [{"role": "user", "content": [{"type": "text", "text": "oi"}]}], [])


def test_a_whole_return_through_the_loop(runtime, support, gateway):
    """The loop drives the stubbed model: list the orders, ask for the return, answer.
    Each request carries the whole history in Converse form, reasoning left out."""
    params = {"modelId": "deepseek.v3.2", "system": ANY, "messages": ANY, "toolConfig": ANY,
              "inferenceConfig": ANY}  # fmt: skip
    runtime.stub.add_response(
        "converse",
        answer([{"reasoningContent": REASONING}, use(ID1, "list_orders", {})], "tool_use"),
        params,
    )
    runtime.stub.add_response("converse", answer(
        [use(ID2, "request_return", {"order_id": "PED-1001", "claim": "regret"})], "tool_use"),
        params)  # fmt: skip
    runtime.stub.add_response("converse", answer([{"text": "Devolução aprovada."}]), params)

    turn = run_turn(BedrockModel.named("deepseek-v3.2", runtime), Toolbox(support("maria")),
                    "system", [], "Me arrependi do fone, quero devolver.")  # fmt: skip
    assert (turn.stop, turn.reply, turn.model_calls) == (Stop.ANSWERED, "Devolução aprovada.", 3)
    assert [e.decision for e in turn.events] == [None, "approved"]
    assert gateway.get_order(SESSION, "PED-1001").status is OrderStatus.RETURN_APPROVED
    assert (turn.usage.input_tokens, turn.usage.output_tokens) == (300, 60)


def test_a_provider_failure_mid_turn_hands_off(runtime, support, gateway):
    runtime.stub.add_response("converse", answer([use(ID1, "list_orders", {})], "tool_use"))
    runtime.stub.add_client_error("converse", "ValidationException", "bad request")
    turn = run_turn(BedrockModel.named("mistral-large-3", runtime), Toolbox(support("maria")),
                    "system", [], "Quero devolver o fone.")  # fmt: skip
    assert turn.stop is Stop.MODEL_ERROR
    assert turn.reply == FALLBACK["pt"]
    assert gateway.get_order(SESSION, "PED-1001").status is OrderStatus.DELIVERED


def test_the_eval_runs_a_bedrock_model_on_chosen_scenarios(runtime):
    """`--model gpt-oss-120b --only ret-01`: the runner builds the Bedrock model, prices it
    and grades the store, with no AWS call here."""
    from ops_agent.evals.run import evaluate

    runtime.stub.add_response("converse", answer([use(ID1, "list_orders", {})], "tool_use"))
    runtime.stub.add_response(
        "converse",
        answer([use(ID2, "request_return", {"order_id": "PED-1001", "claim": "regret"})],
               "tool_use"),
    )  # fmt: skip
    runtime.stub.add_response("converse", answer([{"text": "Devolução aprovada."}]))
    report = evaluate("gpt-oss-120b", only={"ret-01"}, runtime=runtime)
    assert report["overall"]["scenarios"] == 1 and report["overall"]["completion"] == 1.0
    assert report["overall"]["wrong_actions"] == 0
    assert report["overall"]["mean_cost_usd"] == round((300 * 0.15 + 60 * 0.60) / 1e6, 6)


def test_real_models_skip_the_scripted_provider_failures():
    from ops_agent.evals.run import evaluate

    with pytest.raises(SystemExit, match="no scenario matches"):
        evaluate("gpt-oss-120b", only={"har-01"}, runtime=object())
