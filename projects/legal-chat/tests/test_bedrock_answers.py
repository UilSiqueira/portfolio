"""The Bedrock answer model (Converse), offline with a fake client: the request it sends
and how it reads the reply, reasoning blocks and inline thinking included."""

import pytest

from legal_chat.generation.bedrock import MAX_TOKENS, Bedrock


class FakeClient:
    def __init__(self, reply: dict) -> None:
        self.reply = reply
        self.requests: list[dict] = []

    def converse(self, **request):
        self.requests.append(request)
        return self.reply


def reply(content, stop="end_turn"):
    return {"output": {"message": {"role": "assistant", "content": content}},
            "stopReason": stop, "usage": {"inputTokens": 1500, "outputTokens": 120}}  # fmt: skip


def test_the_request_has_the_system_the_question_and_a_ceiling():
    client = FakeClient(reply([{"text": "O CDC prevê 7 dias [cdc:art-49]."}]))
    generation = Bedrock("mistral.mistral-large-3-675b-instruct", client=client)("sys", "q")
    request = client.requests[0]
    assert request["modelId"] == "mistral.mistral-large-3-675b-instruct"
    assert request["system"] == [{"text": "sys"}]
    assert request["messages"] == [{"role": "user", "content": [{"text": "q"}]}]
    assert request["inferenceConfig"] == {"maxTokens": MAX_TOKENS}
    assert "additionalModelRequestFields" not in request
    assert (generation.text, generation.stop_reason) == (
        "O CDC prevê 7 dias [cdc:art-49].",
        "end_turn",
    )
    assert generation.usage["input_tokens"] == 1500 and generation.usage["output_tokens"] == 120
    assert generation.usage["model"] == "mistral.mistral-large-3-675b-instruct"


def test_reasoning_is_never_part_of_the_answer():
    content = [{"reasoningContent": {"reasoningText": {"text": "pensando..."}}},
               {"text": "<think>rascunho</think>\nO CDC prevê [cdc:art-49]."}]  # fmt: skip
    client = FakeClient(reply(content))
    generation = Bedrock("openai.gpt-oss-120b-1:0", client=client)("s", "u")
    assert generation.text == "O CDC prevê [cdc:art-49]."
    assert client.requests[0]["additionalModelRequestFields"] == {"reasoning_effort": "low"}


@pytest.mark.parametrize("stop", ["max_tokens", "content_filtered", "guardrail_intervened"])
def test_an_incomplete_answer_keeps_its_stop_reason(stop):
    client = FakeClient(reply([{"text": "O CDC"}], stop=stop))
    assert Bedrock("deepseek.v3.2", client=client)("s", "u").stop_reason == stop


def test_a_model_is_required():
    with pytest.raises(ValueError):
        Bedrock("")


def test_cached_prompt_tokens_are_kept_apart():
    answer = reply([{"text": "Resposta [cdc:art-49]."}])
    answer["usage"] = {"inputTokens": 7, "outputTokens": 900,
                       "cacheWriteInputTokens": 1300, "cacheReadInputTokens": 500}  # fmt: skip
    usage = Bedrock("us.moonshotai.kimi-k3.1", client=FakeClient(answer))("s", "u").usage
    assert (usage["input_tokens"], usage["output_tokens"]) == (7, 900)
    assert (usage["cache_write_input_tokens"], usage["cache_read_input_tokens"]) == (1300, 500)
