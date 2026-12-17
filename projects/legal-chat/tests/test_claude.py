"""The Claude Platform on AWS client (ADR-0017), offline: the real SDK against a fake
transport, so the request that would leave the Lambda is checked byte for byte."""

import json
from types import SimpleNamespace

import httpx2
import pytest
from anthropic import AnthropicAWS

from legal_chat.generation.claude import GEO, MAX_RETRIES, TIMEOUT_S, Claude


def reply(content, stop_reason="end_turn"):
    return {
        "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
        "content": content, "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 1200, "output_tokens": 80, "cache_read_input_tokens": 0},
    }  # fmt: skip


def client_seeing(requests, body):
    def handle(request):
        requests.append(request)
        return httpx2.Response(200, json=body)

    # Dummy credentials: the SDK signs with them; nothing leaves the test.
    return AnthropicAWS(
        aws_region="us-east-2", workspace_id="wrkspc_test", aws_access_key="test",
        aws_secret_key="test", max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handle)),
    )  # fmt: skip


def test_the_request_is_signed_pinned_to_the_us_and_keyless():
    requests = []
    content = [{"type": "thinking", "thinking": "", "signature": "x"},
               {"type": "text", "text": "O CDC prevê 7 dias [cdc:art-49]."}]  # fmt: skip
    generate = Claude("claude-haiku-5-5", client=client_seeing(requests, reply(content)))

    generation = generate("system text", "<question>q</question>")

    request = requests[0]
    assert str(request.url) == "https://aws-external-anthropic.us-east-2.api.aws/v1/messages"
    assert request.headers["authorization"].startswith("AWS4-HMAC-SHA256 ")  # SigV4, no key
    assert "x-api-key" not in request.headers
    assert request.headers["anthropic-workspace-id"] == "wrkspc_test"
    body = json.loads(request.content)
    assert body["inference_geo"] == GEO == "us"
    assert body["model"] == "claude-haiku-5-5"  # bare id, no "anthropic." prefix
    assert body["system"] == "system text"
    assert body["messages"] == [{"role": "user", "content": "<question>q</question>"}]
    assert body["output_config"] == {"effort": "low"}
    # Only the text reaches the answer; thinking blocks never do.
    assert generation.text == "O CDC prevê 7 dias [cdc:art-49]."
    assert generation.stop_reason == "end_turn"
    assert generation.usage == {"model": "claude-haiku-5-5", "input_tokens": 1200,
                                "output_tokens": 80, "cache_read_input_tokens": 0}  # fmt: skip


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_an_incomplete_answer_keeps_its_stop_reason(stop):
    requests = []
    body = reply([{"type": "text", "text": "O CDC"}], stop_reason=stop)
    generation = Claude("claude-haiku-5-5", client=client_seeing(requests, body))("s", "u")
    assert generation.stop_reason == stop  # the answer flow falls back to sources only


def test_the_default_client_has_bounded_timeouts(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    monkeypatch.setenv("ANTHROPIC_AWS_WORKSPACE_ID", "wrkspc_test")
    client = Claude("claude-haiku-5-5").client
    assert (client.timeout, client.max_retries) == (TIMEOUT_S, MAX_RETRIES)
    assert str(client.base_url).startswith("https://aws-external-anthropic.us-east-2.api.aws")


def test_a_model_is_required():
    with pytest.raises(ValueError):
        Claude("")


def test_text_blocks_are_joined():
    response = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="a "), SimpleNamespace(type="text", text="b")],
        stop_reason=None, usage=SimpleNamespace(input_tokens=1, output_tokens=2),
    )  # fmt: skip
    fake = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: response))
    generation = Claude("m", client=fake)("s", "u")
    assert (generation.text, generation.stop_reason) == ("a b", "unknown")
    assert generation.usage["cache_read_input_tokens"] == 0
