"""The tool-use loop (ADR-0005): hand-written, every limit enforced here, outside the model.

One call to `run_turn` answers one customer message. The loop stops when the model
answers in text, hands off to a person, or hits a budget. On any stop other than a normal
answer the customer gets a fixed message and the case goes to a person; the history is
closed with that message, so the next turn starts from a valid conversation.

Budgets (per customer message):
- tool calls: at most 8 (PLAN.md section 3c);
- write actions (`request_return`, `request_refund`): at most 2;
- model calls: at most 10;
- input tokens: a cap, so a loop that keeps re-reading cannot run up the bill;
- seconds (optional, the web app sets it): no new model call once the turn has run this
  long, so the turn ends, and its spend is counted, before the Lambda's own timeout.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from ops_agent.agent.model import Message, Model, ModelError, Usage
from ops_agent.agent.tools import TOOL_SPECS, WRITE_TOOLS, Toolbox, ToolResult


@dataclass(frozen=True)
class Budgets:
    max_tool_calls: int = 8
    max_write_actions: int = 2
    max_model_calls: int = 10
    max_input_tokens: int = 60_000
    max_seconds: float | None = None  # None: no time limit (evals, scripts)


DEFAULT_BUDGETS = Budgets()


class Stop(StrEnum):
    ANSWERED = "answered"
    HANDOFF = "handoff"  # the model called handoff_to_human
    STEP_BUDGET = "step_budget"
    TOKEN_BUDGET = "token_budget"
    TIME_BUDGET = "time_budget"
    MODEL_ERROR = "model_error"
    REFUSAL = "refusal"  # the provider's safety stop
    MAX_TOKENS = "max_tokens"


# Fixed texts for every stop that is not a normal answer. They promise only a handoff.
FALLBACK = {
    "pt": "Vou passar seu atendimento para uma pessoa da nossa equipe, que vai continuar "
    "daqui. Nenhuma outra ação foi feita no seu pedido.",
    "en": "I'm passing your case to a person on our team, who will take it from here. No "
    "other action was taken on your order.",
}


@dataclass(frozen=True)
class ToolEvent:
    """One line of the side panel: what the agent asked and what the backend decided."""

    name: str
    input: Any
    result: dict[str, Any]
    is_error: bool
    decision: str | None  # the backend's decision on write tools
    blocked_by: str | None = None  # the loop's own guard, when the tool did not run


@dataclass
class TurnResult:
    reply: str
    stop: Stop
    messages: list[Message]  # the whole history, ready for the next turn
    events: list[ToolEvent] = field(default_factory=list)
    usage: Usage = Usage()
    model_calls: int = 0
    seconds: float = 0.0

    @property
    def tool_calls(self) -> int:
        return len(self.events)


def run_turn(
    model: Model,
    toolbox: Toolbox,
    system: str,
    history: list[Message],
    user_text: str,
    budgets: Budgets = DEFAULT_BUDGETS,
    lang: str = "pt",
) -> TurnResult:
    started = time.perf_counter()
    messages = [*history, {"role": "user", "content": [{"type": "text", "text": user_text}]}]
    result = TurnResult(reply="", stop=Stop.ANSWERED, messages=messages)
    writes = 0

    def finish(stop: Stop, reply: str | None = None) -> TurnResult:
        result.stop = stop
        result.reply = reply if reply is not None else FALLBACK.get(lang, FALLBACK["en"])
        if stop is not Stop.ANSWERED and messages[-1]["role"] == "user":
            # close the history with what the customer saw
            text = [{"type": "text", "text": result.reply}]
            messages.append({"role": "assistant", "content": text})
        result.seconds = time.perf_counter() - started
        return result

    while True:
        if result.model_calls >= budgets.max_model_calls:
            return finish(Stop.STEP_BUDGET)
        elapsed = time.perf_counter() - started
        if budgets.max_seconds is not None and elapsed >= budgets.max_seconds:
            return finish(Stop.TIME_BUDGET)
        try:
            reply = model.reply(system, messages, TOOL_SPECS)
        except ModelError:
            return finish(Stop.MODEL_ERROR)
        result.model_calls += 1
        result.usage += reply.usage
        messages.append({"role": "assistant", "content": reply.content})

        if reply.stop_reason == "refusal":
            messages.pop()
            return finish(Stop.REFUSAL)
        if result.usage.input_tokens > budgets.max_input_tokens:
            messages.pop()  # never leave a tool_use without its result
            return finish(Stop.TOKEN_BUDGET)

        tool_uses = [b for b in reply.content if b.get("type") == "tool_use"]
        if not tool_uses:
            text = "".join(b.get("text", "") for b in reply.content if b.get("type") == "text")
            if reply.stop_reason == "max_tokens" or not text.strip():
                messages.pop()
                return finish(Stop.MAX_TOKENS)
            return finish(Stop.ANSWERED, text)

        blocks = []
        handoff = over_budget = False
        for use in tool_uses:
            name, args = use.get("name", ""), use.get("input")
            guard = None
            if result.tool_calls >= budgets.max_tool_calls:
                guard, over_budget = "step_budget", True
            elif name in WRITE_TOOLS and writes >= budgets.max_write_actions:
                guard = "write_budget"
            if guard:
                tr = ToolResult({"error": f"{guard} reached: hand off to a person"}, is_error=True)
            else:
                tr = toolbox.run(use["id"], name, args)
                if name in WRITE_TOOLS and not tr.is_error:
                    writes += 1  # an attempt counts, whatever the backend decided
                handoff = handoff or tr.handoff
            decision = tr.outcome.decision.value if tr.outcome else None
            result.events.append(ToolEvent(name, args, tr.content, tr.is_error, decision, guard))
            blocks.append(tr.block(use["id"]))
        messages.append({"role": "user", "content": blocks})

        if handoff:
            return finish(Stop.HANDOFF)
        if over_budget:
            return finish(Stop.STEP_BUDGET)
