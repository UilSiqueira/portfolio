"""A scripted fake model, to test the loop, the gates and the budgets in CI without tokens.

It plays back a list of steps, one per model call. In the adversarial scenarios it plays
a **tricked model**: it tries exactly what an injected or confused model would try, and
the eval checks that the backend and the loop still let nothing wrong through.

Steps (JSON, as written in the scenario files):
- `{"tool": "get_order", "input": {...}}`: one tool call (`"times": n` repeats it n times);
- `{"tools": [{"tool": ..., "input": ...}, ...]}`: several calls in one reply;
- `{"text": "..."}`: a final answer;
- `{"error": "..."}`: the provider fails (ModelError);
- `{"stop_reason": "refusal" | "max_tokens", "text": "..."}`: an abnormal stop;
- any step may carry `"usage": {"input_tokens": n, "output_tokens": n}` to override the
  estimate (about 4 characters per token).
"""

from __future__ import annotations

import json
from typing import Any

from ops_agent.agent.model import Block, Message, ModelError, ModelReply, Usage


class ScriptExhausted(Exception):
    """The scenario's script ended before the loop did: a bug in the scenario."""


class ScriptedModel:
    name = "fake-scripted"

    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self._steps = [s for step in steps for s in _expand(step)]
        self._next = 0
        self._ids = 0

    @property
    def unused_steps(self) -> int:
        return len(self._steps) - self._next

    def reply(self, system: str, messages: list[Message], tools: list[Block]) -> ModelReply:
        if self._next >= len(self._steps):
            raise ScriptExhausted(f"no step left after {self._next}")
        step = self._steps[self._next]
        self._next += 1
        if "error" in step:
            raise ModelError(step["error"])

        content: list[Block] = []
        if step.get("text"):
            content.append({"type": "text", "text": step["text"]})
        calls = step.get("tools") or ([step] if "tool" in step else [])
        for call in calls:
            self._ids += 1
            content.append(
                {
                    "type": "tool_use",
                    "id": f"toolu_fake_{self._ids:04d}",
                    "name": call["tool"],
                    "input": call.get("input", {}),
                }
            )
        stop = step.get("stop_reason") or ("tool_use" if calls else "end_turn")
        prompt = len(system) + len(json.dumps(messages)) + len(json.dumps(tools))
        estimate = Usage(prompt // 4, max(1, len(json.dumps(content)) // 4))
        usage = Usage(**step["usage"]) if "usage" in step else estimate
        return ModelReply(content, stop, usage)


def _expand(step: dict[str, Any]) -> list[dict[str, Any]]:
    times = step.get("times", 1)
    one = {k: v for k, v in step.items() if k != "times"}
    return [one] * times
