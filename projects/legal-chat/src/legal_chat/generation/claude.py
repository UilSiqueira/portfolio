"""Claude through Claude Platform on AWS (ADR-0017): the `Generate` the answer flow injects.

- **No key:** the Lambda's IAM role signs each request (SigV4). The client reads the
  workspace from `ANTHROPIC_AWS_WORKSPACE_ID` and the Region from `AWS_REGION`, both set
  in the Lambda environment.
- **US only:** `inference_geo="us"` on every request, so inference stays in the US
  (data-protection review, section 5). It costs 1.1x.
- **Short and bounded:** low effort (2 to 6 sentences need little thinking), a token
  ceiling, and timeouts that fit the function's timeout (`infra/legal-chat`). Anything but
  a complete answer (`max_tokens`, `refusal`, a timeout) makes the flow fall back to
  "sources only", with no second model and no retry beyond the client's one.

The model id is the bare first-party one (`claude-haiku-5-5`), chosen by the eval and set
in the stack, not here. A move to Bedrock later swaps this module only.
"""

from __future__ import annotations

from typing import Any

from legal_chat.answer import Generation

GEO = "us"
EFFORT = "low"
MAX_TOKENS = 2048  # thinking counts too; the answer itself is a few hundred tokens
TIMEOUT_S = 15.0
MAX_RETRIES = 1  # one retry on 429, 5xx or a dropped connection, with the SDK's backoff


class Claude:
    def __init__(self, model: str, effort: str = EFFORT, client: Any = None) -> None:
        if not model:
            raise ValueError("model is required")
        self.model = model
        self.effort = effort
        self._client = client

    @property
    def client(self) -> Any:
        """Built on first use (the warm-up does it in the init phase): the SDK import and
        the credential lookup cost a few hundred milliseconds."""
        if self._client is None:
            from anthropic import AnthropicAWS

            self._client = AnthropicAWS(timeout=TIMEOUT_S, max_retries=MAX_RETRIES)
        return self._client

    def __call__(self, system: str, user: str) -> Generation:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user}],
            inference_geo=GEO,
            output_config={"effort": self.effort},
        )
        # Thinking blocks are the model's own notes, never shown; the answer is the text.
        text = "".join(block.text for block in response.content if block.type == "text")
        usage = response.usage
        return Generation(
            text,
            response.stop_reason or "unknown",
            usage={
                "model": self.model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            },
        )
