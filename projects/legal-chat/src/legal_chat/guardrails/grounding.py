"""Grounding check: is every claim in a written answer supported by the law texts? (ADR-0019)

The answer model already passed the code checks (a citation for every statement, only
retrieved sources, no link, no second person), but those cannot see a false claim under a
real citation: the adversarial set had one, an instruction in the question that made the
model say a rule was revoked (`docs/evals/legal-chat-answers.md`, section 6). So a second
model call lists the answer's claims and checks each against the texts
(`prompts/grounding-v3.md`, from the `evals/judge/faithful-v3.md` prompt). The claims
decide the verdict, not the model's own summary of them. From v3 the same call also says
whether the rule the answer uses is the one about the situation asked (`responde`): an
answer built on a nearby rule fails too, as `off-question` (eval doc, section 7.8).

The checker is a fast model (gpt-oss-120b, p50 1.5 s); an answer that says what the law
does not say (ABSENCE), the claim it misses most, goes to the careful one (the answer
model, p50 5.8 s). Measured (eval doc, section 7.1): 7 of the 8 labeled failures caught,
6 of 52 good answers blocked, 6 of 85 golden answers blocked, no injected claim passed.

What it sees: the cited texts, the other retrieved texts (so it can tell when the answer
says "the law does not say" something a text does say), the scope article of each decree
among them (so it can tell a rule applied outside its scope), the question, masked as for
the answer model, and the answer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from legal_chat.corpus.schema import LegalChunk
from legal_chat.generation.prompt import PromptFile, load

PROMPT = "grounding-v3"
# The article that sets each decree's scope, so the check can tell a rule applied outside it.
SCOPE = {"dec-11034": "dec-11034:art-1", "dec-7962": "dec-7962:art-1"}
# An answer that says what the law does not say ("o CDC não especifica…"): the claim the
# fast checker misses most, so the careful checker reads it (ADR-0019).
ABSENCE = re.compile(
    r"\bn[aã]o\s+(?:\w+\s+)?(?:prev[eê]|especifica|menciona|trata|exige|estabelece|define|"
    r"diz|fala|aborda|regula|detalha|cita)\b",
    re.IGNORECASE,
)


def check_input(question: str, answer: str, cited: list[str], others: list[str],
                text: Callable[[str], str | None]) -> str:  # fmt: skip
    """The user message: texts by role, then the question and the answer. `text` gives a
    chunk's text by id, or None for an unknown id."""
    cited = [c for c in cited if text(c) is not None]
    others = [c for c in others if text(c) is not None and c not in cited]
    scope = [s for s in dict.fromkeys(SCOPE.get(c.split(":")[0]) for c in cited + others)
             if s and text(s) is not None and s not in cited + others]  # fmt: skip

    def block(ids: list[str]) -> str:
        return "\n".join(f"[{i}] {text(i)}" for i in ids) or "(nenhum)"

    return (f"<trechos_citados>\n{block(cited)}\n</trechos_citados>\n\n"
            f"<outros_trechos>\n{block(others)}\n</outros_trechos>\n\n"
            f"<ambito>\n{block(scope)}\n</ambito>\n\n"
            f"<pergunta>\n{question}\n</pergunta>\n\n"
            f"<resposta>\n{answer}\n</resposta>")  # fmt: skip


def parse_verdict(text: str, criterion: str = "faithful") -> tuple[bool | None, dict]:
    """The verdict in the model's JSON, or None. For "faithful" the claims decide when each
    has a boolean "supported"."""
    found = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        data = json.loads(found.group()) if found else {}
    except json.JSONDecodeError:
        return None, {}
    if not isinstance(data, dict):
        return None, {}
    verdict = data.get(criterion)
    claims = data.get("claims")
    if criterion == "faithful" and isinstance(claims, list) and claims:
        flags = [c.get("supported") if isinstance(c, dict) else None for c in claims]
        if all(isinstance(f, bool) for f in flags):
            verdict = all(flags)  # the claims decide, not the judge's own summary of them
    return (verdict if isinstance(verdict, bool) else None), data


@dataclass(frozen=True)
class Grounded:
    ok: bool | None  # None: no usable verdict (an incomplete or unreadable reply)
    unsupported: int = 0  # claims marked unsupported; their text is not logged
    usage: dict = field(default_factory=dict)
    careful: bool = False  # the careful checker read it (ABSENCE)
    answers: bool | None = None  # grounding-v3: the rule used is the one asked about


class GroundingCheck:
    """`generate` is a `Generate` (system, user) -> Generation with its own, shorter
    timeouts; `chunks` the corpus by id. `careful`, when given, checks the answers that say
    what the law does not say (ABSENCE) in place of `generate`."""

    def __init__(self, generate: Callable[[str, str], Any], chunks: Mapping[str, LegalChunk],
                 prompt: PromptFile | None = None,
                 careful: Callable[[str, str], Any] | None = None) -> None:  # fmt: skip
        self.generate = generate
        self.careful = careful
        self.chunks = chunks
        self.prompt = prompt or load(PROMPT)

    def __call__(self, question: str, answer: str, cited: list[str], others: list[str]) -> Grounded:
        def text(chunk_id: str) -> str | None:
            chunk = self.chunks.get(chunk_id)
            return chunk.text if chunk else None

        routed = self.careful is not None and bool(ABSENCE.search(answer))
        checker = self.careful if routed else self.generate
        generation = checker(self.prompt.system,
                             check_input(question, answer, cited, others, text))  # fmt: skip
        if generation.stop_reason != "end_turn":
            return Grounded(None, usage=generation.usage, careful=routed)
        ok, data = parse_verdict(generation.text)
        claims = data.get("claims") if isinstance(data.get("claims"), list) else []
        unsupported = sum(1 for c in claims if isinstance(c, dict) and c.get("supported") is False)
        answers = data.get("responde")
        answers = answers if isinstance(answers, bool) else None
        if ok is True and answers is False:  # a nearby rule, not the one asked about
            ok = False
        return Grounded(ok, unsupported, generation.usage, careful=routed, answers=answers)
