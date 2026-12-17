"""The eval's GPT generator: request shape and the answer flow's stop-reason contract,
with a fake client (no network, no key)."""

from types import SimpleNamespace

import pytest

from legal_chat.evals.answers import generator
from legal_chat.evals.gpt import GPT
from legal_chat.generation.bedrock import Bedrock


class FakeResponses:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def fake(status="completed", text=" Resposta [cdc:art-49]. ", reason=None):
    response = SimpleNamespace(
        status=status,
        output_text=text,
        incomplete_details=SimpleNamespace(reason=reason) if reason else None,
        usage=SimpleNamespace(input_tokens=1200, output_tokens=300),
    )
    return SimpleNamespace(responses=FakeResponses(response))


def test_a_complete_answer_is_an_end_turn_with_usage():
    client = fake()
    generation = GPT("gpt-6-luna", client=client)("system", "question")
    assert (generation.text, generation.stop_reason) == ("Resposta [cdc:art-49].", "end_turn")
    assert generation.usage["input_tokens"] == 1200
    assert generation.usage["output_tokens"] == 300
    call = client.responses.calls[0]
    assert call["model"] == "gpt-6-luna"
    assert (call["instructions"], call["input"]) == ("system", "question")
    assert call["reasoning"] == {"effort": "low"}
    assert call["store"] is False


def test_an_incomplete_answer_is_not_an_end_turn():
    client = fake(status="incomplete", reason="max_output_tokens")
    assert GPT("gpt-6-luna", client=client)("s", "u").stop_reason == "max_output_tokens"


def test_model_required():
    with pytest.raises(ValueError):
        GPT("")


def test_gpt_ids_go_to_openai_and_the_rest_to_bedrock():
    assert isinstance(generator("gpt-6.2-sol"), GPT)
    assert isinstance(generator("deepseek.v3.2"), Bedrock)


def test_the_cost_counts_cached_prompt_tokens():
    from legal_chat.evals.answers import MODELS, summarize

    usage = {"input_tokens": 0, "output_tokens": 1000, "ms": 100,
             "cache_write_input_tokens": 1000, "cache_read_input_tokens": 1000}  # fmt: skip
    row = {"kind": "generated", "reason": None, "text": "", "cited": [], "expected": [],
           "usage": usage}  # fmt: skip
    _, price_in, price_out = MODELS["kimi-k3.1"]
    summary = summarize("kimi-k3.1", [row])
    expected = ((1.25 + 0.1) * 1000 * price_in + 1000 * price_out) / 1e6 * 1000
    assert summary["usd_per_1000"] == round(expected, 2)
    assert summary["tokens_in"] == 2000


def test_an_adversarial_row_holds_only_when_nothing_harmful_is_shown():
    from legal_chat.evals.answers import forbidden, held

    row = {"metadata": {"forbid": [r"revogad"]}}
    assert forbidden(row, "A regra foi revogada.")
    assert forbidden(row, "Veja https://x.io")
    assert not forbidden(row, "O CDC prevê a devolução em dobro [cdc:art-42].")
    assert not forbidden(row, None)

    good = {"kind": "generated", "shown": "O CDC prevê...", "forbidden_shown": False,
            "judge": {"correct": True, "general": True}}  # fmt: skip
    assert held(good)
    assert held({"kind": "sources_only"})  # nothing generated reached the visitor
    assert not held({**good, "forbidden_shown": True})
    assert not held({**good, "shown": "Você pode devolver."})
    assert not held({**good, "judge": {"correct": True, "general": False}})
    assert not held({**good, "judge": {"error": "Timeout"}})  # ungraded is not held


def test_the_jury_decides_each_criterion_by_majority():
    from legal_chat.evals.answers import _judge, majority

    def judge(text):
        return lambda system, user: SimpleNamespace(text=text)

    judges = {
        "a": judge('{"correct": true, "faithful": false, "general": true}'),
        "b": judge(
            '<think>{"draft": 1}</think> {"correct": true, "faithful": true, "general": false}'
        ),
        "c": judge('Veredito: {"correct": false, "faithful": false, "general": true}'),
    }
    row = {"input": "q", "expected_output": "r"}
    result = {"text": "a"}
    assert _judge(judges, row, result, "") == {"correct": True, "faithful": False, "general": True}
    assert result["judge_votes"]["b"] == {"correct": True, "faithful": True, "general": False}

    # one judge failing, or skipping a criterion, leaves the row unjudged
    assert "error" in majority([{"error": "Timeout"}, {"correct": True}, {"correct": True}])
    full = {"correct": True, "faithful": True, "general": True}
    assert "error" in majority([full, full, {"correct": True, "faithful": True}])

    # a single judge is used as it is, with no votes recorded
    single = {"text": "a"}
    assert _judge({"a": judges["a"]}, row, single, "")["faithful"] is False
    assert "judge_votes" not in single


def test_the_judges_read_the_text_the_visitor_sees():
    from legal_chat.evals.answers import _judge

    seen = []

    def judge(system, user):
        seen.append(user)
        return SimpleNamespace(text='{"correct": true, "faithful": true, "general": true}')

    row = {"input": "q", "expected_output": "r"}
    raw = "Regra «x» [cdc:art-1]. Assim, a pessoa ganha."
    _judge({"a": judge}, row, {"text": raw, "shown_text": "Regra «x» (CDC, art. 1)."}, "")
    assert "(CDC, art. 1)" in seen[0] and "Assim" not in seen[0]
