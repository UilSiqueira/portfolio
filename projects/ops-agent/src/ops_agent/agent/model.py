"""The model as the loop sees it: one call, Messages-API-shaped content blocks in and out.

Messages and replies use the Anthropic Messages API block format (`text`, `tool_use`,
`tool_result`), so the real adapter (slice 3, Bedrock or the Anthropic API) passes them
through unchanged. The assistant's content goes back into the history exactly as it came,
thinking blocks included: models with preserved thinking reject edited history.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

Block = dict[str, Any]
Message = dict[str, Any]  # {"role": "user" | "assistant", "content": [Block, ...]}


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens
        )


@dataclass(frozen=True)
class ModelReply:
    content: list[Block]
    stop_reason: str  # "end_turn" | "tool_use" | "max_tokens" | "refusal" | ...
    usage: Usage


class ModelError(Exception):
    """The provider failed (timeout, throttling, 5xx) after the adapter's own retries."""


class Model(Protocol):
    name: str  # pricing key, e.g. "claude-haiku-5-5"

    def reply(self, system: str, messages: list[Message], tools: list[Block]) -> ModelReply: ...
