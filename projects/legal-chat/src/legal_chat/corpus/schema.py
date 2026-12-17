"""The unit of retrieval: one article of a norm, or one STJ súmula."""

import re
from dataclasses import asdict, dataclass, field
from typing import Literal

# Where an article's text starts a new part: a paragraph ("§ 2º", "Parágrafo único"), or,
# before the first paragraph, an item of the caput ("VII - ...").
_PARAGRAPH = re.compile(r"^(?:§|Parágrafo único)")
_ITEM = re.compile(r"^[IVXLC]+\s*[-–]")

ChunkKind = Literal["article", "sumula"]


@dataclass(frozen=True)
class LegalChunk:
    id: str  # "cdc:art-49", "dec-7962:art-5", "stj:sumula-297"
    kind: ChunkKind
    norm: str  # norm key ("cdc") or "stj"
    label: str  # how an answer cites it: "CDC, art. 49" / "Súmula 297 do STJ"
    hierarchy: tuple[str, ...]  # e.g. ("Título I — ...", "Capítulo VI — ...", "Seção II — ...")
    text: str  # the article (caput, paragraphs, items) or the súmula statement
    url: str  # official source the citation links to
    snapshot: str  # source commit the text came from
    notes: tuple[str, ...] = ()  # amendment notes ("redação dada pela Lei ..."), kept out of text
    references: tuple[str, ...] = ()  # súmula -> chunk ids of the articles it interprets
    area: str = ""  # súmula subject area, e.g. "DIREITO DO CONSUMIDOR - INSTITUIÇÕES FINANCEIRAS"

    @property
    def context_text(self) -> str:
        """Text to index: the hierarchical path in front of the content (contextual retrieval)."""
        path = " › ".join((self.label, *self.hierarchy))
        return f"{path}\n{self.text}"

    @property
    def parts(self) -> list[str]:
        """Texts to index besides the whole article, so a question about one paragraph is
        not lost in a long article (art. 43: access, five years, prior notice,
        correction): each paragraph, or each item of the caput, with the path and the
        caput in front. Empty for a text with one part. The article is still what is
        cited and shown; a part only ranks it (parent-child retrieval)."""
        lines = [line for line in self.text.split("\n") if line.strip()]
        caput, groups, in_paragraphs = lines[0], [], False
        for line in lines[1:]:
            paragraph = bool(_PARAGRAPH.match(line))
            in_paragraphs = in_paragraphs or paragraph
            if paragraph or (not in_paragraphs and _ITEM.match(line)) or not groups:
                groups.append([line])
            else:
                groups[-1].append(line)
        if len(groups) < 2:
            return []
        path = " › ".join((self.label, *self.hierarchy))
        return [f"{path}\n{caput}\n" + "\n".join(group) for group in groups]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["context_text"] = self.context_text
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "LegalChunk":
        data = {k: v for k, v in data.items() if k != "context_text"}
        for key in ("hierarchy", "notes", "references"):
            data[key] = tuple(data.get(key, ()))
        return cls(**data)


@dataclass
class ParseReport:
    """What a parse kept and skipped, so a build can check counts."""

    norm: str
    articles_seen: int = 0
    skipped: list[str] = field(default_factory=list)  # ids skipped (vetoed or revoked)
