"""Answer models on Amazon Bedrock through the Converse API: the `Generate` the answer flow
injects while Claude is not available to this account (ADR-0018).

- **No key:** the Lambda's IAM role (`bedrock:InvokeModel`), the same as the embeddings.
- **US only:** on-demand models run in us-east-2; cross-Region ones go through their `us.`
  profile, which routes only among US Regions. AWS is the only operator, with the
  account's retention mode `none` (data-protection review, sections 1 and 2).
- **One API for every provider:** Converse takes the same request for Mistral, Qwen,
  DeepSeek, Kimi, gpt-oss or Nova; the model id is set in the stack, chosen by the answer
  eval (`evals/answers.py`).
- **Bounded:** a token ceiling (reasoning models count their thinking too) and timeouts
  that fit the function's. Anything but a complete answer makes the flow fall back to
  "sources only".

Reasoning models return their thinking in `reasoningContent` blocks, which are skipped;
a few write it inline between `<think>` tags, which are removed. Some models (Kimi) get
automatic prompt caching: their prompt is then billed as cache writes and reads, which the
usage keeps apart from `input_tokens`.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from typing import Any

from legal_chat.answer import Generation

REGION = "us-east-2"
MAX_TOKENS = 4096
CONNECT_TIMEOUT_S = 2
READ_TIMEOUT_S = 20
MAX_ATTEMPTS = 2  # one retry on throttling or a 5xx, with the SDK's backoff
THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
# Request fields some models need: gpt-oss thinks briefly on a short, grounded answer.
EXTRA = {"openai.gpt-oss": {"reasoning_effort": "low"}}


def _extra(model: str) -> dict:
    return next((fields for prefix, fields in EXTRA.items() if prefix in model), {})


class Bedrock:
    def __init__(self, model: str, client: Any = None, max_tokens: int = MAX_TOKENS,
                 read_timeout: int = READ_TIMEOUT_S,
                 max_attempts: int = MAX_ATTEMPTS) -> None:  # fmt: skip
        if not model:
            raise ValueError("model is required")
        self.model = model
        self.max_tokens = max_tokens
        self.read_timeout, self.max_attempts = read_timeout, max_attempts
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            retries = {"mode": "standard", "max_attempts": self.max_attempts}
            config = Config(connect_timeout=CONNECT_TIMEOUT_S, read_timeout=self.read_timeout,
                            retries=retries)  # fmt: skip
            self._client = boto3.client("bedrock-runtime", region_name=REGION, config=config)
        return self._client

    def _request(self, system: str, user: str) -> dict:
        request: dict = {
            "modelId": self.model,
            "system": [{"text": system}],
            "messages": [{"role": "user", "content": [{"text": user}]}],
            "inferenceConfig": {"maxTokens": self.max_tokens},
        }
        if extra := _extra(self.model):
            request["additionalModelRequestFields"] = extra
        return request

    def stream(self, system: str, user: str) -> Iterator[str | Generation]:
        """ConverseStream: the text as it is written, then the whole answer as a
        `Generation` (ADR-0020). Reasoning blocks are skipped, as in `__call__`; an error
        in the stream raises from the iteration."""
        started = time.perf_counter()
        response = self.client.converse_stream(**self._request(system, user))
        parts: list[str] = []
        stop, usage, first_ms = "unknown", {}, None
        for event in response["stream"]:
            if "contentBlockDelta" in event:
                text = event["contentBlockDelta"].get("delta", {}).get("text")
                if text:
                    if first_ms is None:
                        first_ms = round((time.perf_counter() - started) * 1000)
                    parts.append(text)
                    yield text
            elif "messageStop" in event:
                stop = event["messageStop"].get("stopReason") or "unknown"
            elif "metadata" in event:
                usage = event["metadata"].get("usage", {})
        yield Generation(
            THINK.sub("", "".join(parts)).strip(),
            stop,
            usage={
                "model": self.model,
                "input_tokens": usage.get("inputTokens", 0),
                "output_tokens": usage.get("outputTokens", 0),
                "cache_read_input_tokens": usage.get("cacheReadInputTokens", 0),
                "cache_write_input_tokens": usage.get("cacheWriteInputTokens", 0),
                "ms": round((time.perf_counter() - started) * 1000),
                "first_ms": first_ms,
            },
        )

    def __call__(self, system: str, user: str) -> Generation:
        started = time.perf_counter()
        response = self.client.converse(**self._request(system, user))
        ms = round((time.perf_counter() - started) * 1000)
        blocks = response.get("output", {}).get("message", {}).get("content", [])
        text = "".join(block["text"] for block in blocks if "text" in block)
        usage = response.get("usage", {})
        return Generation(
            THINK.sub("", text).strip(),
            response.get("stopReason") or "unknown",
            usage={
                "model": self.model,
                "input_tokens": usage.get("inputTokens", 0),
                "output_tokens": usage.get("outputTokens", 0),
                "cache_read_input_tokens": usage.get("cacheReadInputTokens", 0),
                "cache_write_input_tokens": usage.get("cacheWriteInputTokens", 0),
                "ms": ms,
            },
        )
