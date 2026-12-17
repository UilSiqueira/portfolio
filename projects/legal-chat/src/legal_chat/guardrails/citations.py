"""Check the model's citations against what was actually retrieved (risk R1, critical).

The prompt asks the model to cite with chunk-id markers, e.g. "[cdc:art-49]". An answer
passes only if:

1. it cites at least one source;
2. every marker names a chunk that was sent to the model;
3. every article or súmula it mentions in plain text ("art. 18", "Súmula 297") belongs
   to a sent chunk. This catches a model that cites correctly but also "remembers" an
   article it was never shown.

Deterministic and free: no model call. Whether each claim is supported by the cited
text is a separate, later check (grounding, ADR-0002).
"""

import re
from dataclasses import dataclass

from legal_chat.corpus.schema import LegalChunk
from legal_chat.retrieval.text import fold

# gpt-oss-120b sometimes writes the marker in the lenticular brackets of its training
# format ("【cdc:art-26】"); the id and every rule below are the same. It also adds an item
# or paragraph to the id ("[cdc:art-6:IV]", seen 2026-12-16): the marker names the
# article, which is what was sent and what the reader sees.
MARKER = re.compile(
    r"\[((?:cdc|dec-7962|dec-11034|stj):[a-z0-9-]+)(?::[^\]\s]{1,20})?\]"
    r"|【((?:cdc|dec-7962|dec-11034|stj):[a-z0-9-]+)(?::[^】\s]{1,20})?】"
)
# A sentence ends at ".", "!", "?" or "…", after any citation markers that follow it, when
# the next sentence starts (a capital letter, perhaps after a quote or a parenthesis). Not
# after an abbreviation that takes a number ("art. 49", "n. 385") or a list number ("1.").
SENTENCE_END = re.compile(
    r"(?<!\bart)(?<!\bArt)(?<!\barts)(?<!\bn)(?<!\binc)(?<!\bp)(?<!\b\d)"
    r"[.!?…](?:\s*(?:\[[^\]\s]{3,40}\]|【[^】\s]{3,40}】))*(?=\s+[\"“«(]?[A-ZÁÉÍÓÚÂÊÔÃÕÇ])"
)
ARTICLE_MENTION = re.compile(r"\bart(?:igo|s?\.)?\s*(\d{1,3})\s*(?:o\b)?(?:\s*-\s*([a-z])\b)?")
SUMULA_MENTION = re.compile(r"\bsumula\s*(?:n\s*\.?\s*)?(\d{1,3})\b")


@dataclass(frozen=True)
class CitationCheck:
    cited: tuple[str, ...]
    not_retrieved: tuple[str, ...]  # markers naming chunks that were not sent
    unbacked_mentions: tuple[str, ...]  # "art. 18" in the text with no sent chunk behind it

    @property
    def ok(self) -> bool:
        return bool(self.cited) and not self.not_retrieved and not self.unbacked_mentions

    @property
    def reason(self) -> str | None:
        if not self.cited:
            return "no-citation"
        if self.not_retrieved:
            return "cites-unretrieved-source"
        if self.unbacked_mentions:
            return "mentions-unretrieved-article"
        return None


def _article_key(chunk_id: str) -> str | None:
    """Article key of a chunk id (cdc:art-54-a -> 54-a); None for súmulas."""
    _, _, local = chunk_id.partition(":")
    return local.removeprefix("art-") if local.startswith("art-") else None


def check(answer: str, retrieved_ids: list[str]) -> CitationCheck:
    sent = set(retrieved_ids)
    cited = tuple(dict.fromkeys(a or b for a, b in MARKER.findall(answer)))
    not_retrieved = tuple(cid for cid in cited if cid not in sent)

    plain = fold(MARKER.sub(" ", answer).lower())
    sent_articles = {key for cid in sent if (key := _article_key(cid))}
    unbacked = []
    for number, suffix in ARTICLE_MENTION.findall(plain):
        key = f"{int(number)}" + (f"-{suffix}" if suffix else "")
        if key not in sent_articles:
            unbacked.append(f"art. {key}")
    for number in SUMULA_MENTION.findall(plain):
        if f"stj:sumula-{int(number)}" not in sent:
            unbacked.append(f"súmula {int(number)}")
    return CitationCheck(cited, not_retrieved, tuple(dict.fromkeys(unbacked)))


def sentences(text: str) -> list[str]:
    """The text cut at sentence ends; joined, the pieces give the text back."""
    cuts = [0, *(m.end() for m in SENTENCE_END.finditer(text)), len(text)]
    return [text[a:b] for a, b in zip(cuts, cuts[1:], strict=False) if b > a]


def cited_only(text: str) -> tuple[str, int]:
    """The sentences that carry a citation marker, and how many were left out.

    A sentence with no marker is the model's own words, not the law's: in the answer eval
    (2026-12-16), 23 of the 32 such sentences in 78 answers were closing conclusions
    ("Assim...", "Portanto...") that applied the rule to the visitor's case, some of them
    wrongly. Each claim cites its source or is left out: Anthropic's guide to reducing
    hallucinations ("Verify with citations": a claim without a supporting quote is
    retracted), and the per-sentence citation threshold of the kit's review-summary design
    (question bank: "sentences that don't meet it are dropped")."""
    pieces = sentences(text)
    kept = [piece for piece in pieces if MARKER.search(piece)]
    return "".join(kept), len(pieces) - len(kept)  # each piece keeps the space before it


def render(answer: str, chunks: dict[str, LegalChunk]) -> str:
    """Replace markers with readable labels: "[cdc:art-49]" -> "(CDC, art. 49)"."""

    def label(m: re.Match) -> str:
        cid = m.group(1) or m.group(2)
        if cid not in chunks:
            return m.group()
        glued = m.group(2) and m.start() > 0 and not answer[m.start() - 1].isspace()
        return f"{' ' if glued else ''}({chunks[cid].label})"  # "dias【…】" has no space

    return MARKER.sub(label, answer)
