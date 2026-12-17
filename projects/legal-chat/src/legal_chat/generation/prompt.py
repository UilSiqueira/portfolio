"""Load a versioned prompt file and build the messages for one question.

The system text is stable (cacheable); sources and question are dynamic and delimited as
data. The prompt id and version go into every trace (kit rule 80-prompts-as-code).
"""

import os
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from pathlib import Path

from legal_chat.corpus.schema import LegalChunk

# The Lambda package ships the prompts elsewhere and says where (scripts/package_lambda.py).
PROMPTS_DIR = Path(
    os.environ.get("LEGAL_CHAT_PROMPTS_DIR") or Path(__file__).resolve().parents[3] / "prompts"
)
NO_BASIS = "SEM_BASE"


@dataclass(frozen=True)
class PromptFile:
    id: str
    version: int
    system: str

    @property
    def ref(self) -> str:
        return f"{self.id}-v{self.version}"


@lru_cache
def load(name: str = "answer-v5") -> PromptFile:
    text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    _, front, body = text.split("---\n", 2)
    meta = dict(line.split(": ", 1) for line in front.strip().splitlines())
    system = body.split("\n## System\n", 1)[1].strip()
    return PromptFile(id=meta["id"], version=int(meta["version"]), system=system)


def user_message(question: str, sources: list[LegalChunk]) -> str:
    """Sources and question, escaped so neither can close or forge a delimiter."""
    blocks = "\n".join(
        f'<source id="{chunk.id}" label="{escape(chunk.label)}">\n'
        f"{escape(chunk.context_text, quote=False)}\n</source>"
        for chunk in sources
    )
    asked = escape(question, quote=False)
    return f"<sources>\n{blocks}\n</sources>\n\n<question>\n{asked}\n</question>"
