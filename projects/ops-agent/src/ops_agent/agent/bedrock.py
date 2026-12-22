"""The model adapter for Amazon Bedrock (Converse API), one adapter for every provider there.

The loop speaks Messages-API blocks (`model.py`); Converse has its own shapes. This module
translates both ways and nothing else: no retries of its own beyond botocore's, no prompt
changes, no tool logic.

Loop (Messages API) -> Converse:
- `text` -> `{"text"}`;
- `tool_use` (id, name, input) -> `{"toolUse": {"toolUseId", "name", "input"}}`;
- `tool_result` (tool_use_id, content, is_error) -> `{"toolResult": {"toolUseId",
  "content": [{"text"}]}}`;
- `reasoning` (`{"type": "reasoning", "converse": {...}}`) <- `{"reasoningContent": {...}}`.

Choices, from the Converse reference (checked 2026-12-21):
- **No `status` on tool results.** Converse accepts it only for Amazon Nova and Anthropic
  models; the error is already in the result's JSON (`{"error": ...}`), which every model
  reads.
- **Reasoning is kept in the history but not sent back** to non-Anthropic models. AWS's
  DeepSeek example strips it before the next turn, and the Kimi model card asks for it.
  Anthropic models need their signed reasoning back unchanged, so for `anthropic.*` ids it
  is sent.
- **Errors:** botocore retries throttling and 5xx (standard mode, 3 attempts); whatever is
  left (access denied, validation, timeouts) becomes `ModelError`, and the loop hands the
  case to a person with its fixed message.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from ops_agent.agent.model import Block, Message, ModelError, ModelReply, Usage

REGION = "us-east-2"
# Short name (the pricing key) -> Bedrock model id. Tool use checked on 2026-12-21 with one
# call each; GPT-6 models and every Claude model are listed but refused for this account.
MODELS: dict[str, str] = {
    "gpt-oss-120b": "openai.gpt-oss-120b-1:0",
    "qwen3-235b": "qwen.qwen3-235b-a22b-2507-v1:0",
    "mistral-large-3": "mistral.mistral-large-3-675b-instruct",
    "deepseek-v3.2": "deepseek.v3.2",
}
STOP_REASONS = {  # Converse -> the loop's stop reasons
    "end_turn": "end_turn",
    "stop_sequence": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "model_context_window_exceeded": "max_tokens",
    "guardrail_intervened": "refusal",
    "content_filtered": "refusal",
}


def client(region: str = REGION, read_timeout: int = 60, max_attempts: int = 3) -> Any:
    """The defaults suit the evals; the web app passes tighter ones (see web/app.py)."""
    config = Config(
        retries={"mode": "standard", "max_attempts": max_attempts},
        connect_timeout=5,
        read_timeout=read_timeout,
    )
    return boto3.client("bedrock-runtime", region_name=region, config=config)


@dataclass
class BedrockModel:
    name: str  # short name, the pricing key
    model_id: str
    max_tokens: int = 1024
    runtime: Any = field(default=None, repr=False)  # a bedrock-runtime client

    @classmethod
    def named(cls, name: str, runtime: Any = None) -> BedrockModel:
        if name not in MODELS:
            raise ValueError(f"unknown model {name!r}; known: {', '.join(MODELS)}")
        return cls(name, MODELS[name], runtime=runtime)

    @property
    def keeps_reasoning(self) -> bool:
        # "anthropic.claude-..." or an inference profile, "us.anthropic.claude-..."
        return "anthropic" in self.model_id.split(".")[:2]

    def reply(self, system: str, messages: list[Message], tools: list[Block]) -> ModelReply:
        runtime = self.runtime or client()
        self.runtime = runtime
        request: dict[str, Any] = {
            "modelId": self.model_id,
            "system": [{"text": system}],
            "messages": to_converse(messages, self.keeps_reasoning),
            "inferenceConfig": {"maxTokens": self.max_tokens},
        }
        if tools:  # Converse rejects an empty tool list
            request["toolConfig"] = {"tools": [tool_spec(t) for t in tools]}
        try:
            out = runtime.converse(**request)
        except (ClientError, BotoCoreError) as error:
            raise ModelError(f"{self.name}: {type(error).__name__}: {error}") from error
        content = from_converse(out["output"]["message"]["content"])
        stop = STOP_REASONS.get(out.get("stopReason", ""), "end_turn")
        usage = out.get("usage", {})
        return ModelReply(
            content, stop, Usage(usage.get("inputTokens", 0), usage.get("outputTokens", 0))
        )


def tool_spec(tool: Block) -> Block:
    return {
        "toolSpec": {
            "name": tool["name"],
            "description": tool["description"],
            "inputSchema": {"json": tool["input_schema"]},
        }
    }


def to_converse(messages: list[Message], keep_reasoning: bool = False) -> list[Message]:
    out = []
    for message in messages:
        blocks = []
        for block in message["content"]:
            kind = block.get("type")
            if kind == "text":
                if block["text"].strip():  # Converse rejects empty text blocks
                    blocks.append({"text": block["text"]})
            elif kind == "tool_use":
                blocks.append({"toolUse": {"toolUseId": block["id"], "name": block["name"],
                                           "input": block.get("input") or {}}})  # fmt: skip
            elif kind == "tool_result":
                text = block["content"]
                if not isinstance(text, str):
                    text = json.dumps(text, ensure_ascii=False)
                blocks.append({"toolResult": {"toolUseId": block["tool_use_id"],
                                              "content": [{"text": text}]}})  # fmt: skip
            elif kind == "reasoning":
                if keep_reasoning:
                    blocks.append({"reasoningContent": block["converse"]})
            else:
                raise ValueError(f"block type {kind!r} has no Converse form")
        if not blocks:  # an assistant turn that was only reasoning: keep the turn valid
            blocks.append({"text": "…"})
        out.append({"role": message["role"], "content": blocks})
    return out


def from_converse(content: list[Block]) -> list[Block]:
    blocks: list[Block] = []
    for block in content:
        if "text" in block:
            blocks.append({"type": "text", "text": block["text"]})
        elif "toolUse" in block:
            use = block["toolUse"]
            blocks.append({"type": "tool_use", "id": use["toolUseId"], "name": use["name"],
                           "input": use.get("input") or {}})  # fmt: skip
        elif "reasoningContent" in block:
            blocks.append({"type": "reasoning", "converse": block["reasoningContent"]})
        # other block kinds (images, citations) are not used by this agent
    return blocks
