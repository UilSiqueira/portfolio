"""GPT through the OpenAI API, for the answer eval only: a reference point next to the
Bedrock models, not a deployed path (GPT leaves AWS; PLAN.md, provider table).

- **Key:** `OPENAI_API_KEY` if set, else the SecureString `/portfolio/evals/openai-api-key`
  in SSM (us-east-2), read into memory and never printed. The person stores it with a
  command that does not echo it (see `make eval-answers`).
- **Same contract as the deployed models:** the `Generate` the answer flow injects, with
  `stop_reason` "end_turn" only for a complete answer and the same usage fields.
- **Not stored at OpenAI:** `store=False`, so the response is not kept for later retrieval.
  The golden-set questions hold no personal data.
- **Bounded:** low reasoning effort, a token ceiling that counts reasoning, a timeout and
  one retry, as on Bedrock.
"""

from __future__ import annotations

import os
import time
from typing import Any

from legal_chat.answer import Generation

KEY_PARAMETER = "/portfolio/evals/openai-api-key"
REGION = "us-east-2"
MAX_TOKENS = 4096
TIMEOUT_S = 30.0
MAX_RETRIES = 1


def api_key() -> str:
    if key := os.environ.get("OPENAI_API_KEY"):
        return key
    import boto3

    ssm = boto3.client("ssm", region_name=REGION)
    try:
        found = ssm.get_parameter(Name=KEY_PARAMETER, WithDecryption=True)
    except ssm.exceptions.ParameterNotFound:
        raise SystemExit(
            f"no OpenAI key: set OPENAI_API_KEY or store it in SSM {KEY_PARAMETER}"
        ) from None
    return found["Parameter"]["Value"]


class GPT:
    def __init__(
        self, model: str, client: Any = None, max_tokens: int = MAX_TOKENS, effort: str = "low"
    ) -> None:
        if not model:
            raise ValueError("model is required")
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(api_key=api_key(), timeout=TIMEOUT_S, max_retries=MAX_RETRIES)
        return self._client

    def __call__(self, system: str, user: str) -> Generation:
        started = time.perf_counter()
        response = self.client.responses.create(
            model=self.model,
            instructions=system,
            input=user,
            reasoning={"effort": self.effort},
            max_output_tokens=self.max_tokens,
            store=False,
        )
        ms = round((time.perf_counter() - started) * 1000)
        if response.status == "completed":
            stop = "end_turn"
        else:
            details = getattr(response, "incomplete_details", None)
            stop = getattr(details, "reason", None) or response.status or "unknown"
        usage = response.usage
        return Generation(
            (response.output_text or "").strip(),
            stop,
            usage={
                "model": self.model,
                "input_tokens": getattr(usage, "input_tokens", 0),
                "output_tokens": getattr(usage, "output_tokens", 0),
                "ms": ms,
            },
        )
