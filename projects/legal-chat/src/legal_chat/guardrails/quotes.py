"""Check that every excerpt the answer quotes from the law is the law's own words.

`answer-v5` asks the model to copy a short excerpt of the text behind each statement,
between guillemets, before the statement's marker: «o fornecedor deverá sanar o vício no
prazo de 30 dias» [cdc:art-18]. Quoting first anchors the model's paraphrase on the text
(quote-first answering: LLMQuoter, 2025; VerbatimRAG, 2025), and the reader sees the
law's words with their conditions.

An excerpt is **verified** if it appears, word for word, in the text of a source cited in
the same sentence (the first marker after it), or of any source sent, when no marker
follows. Compared after folding case and spaces, dashes and the ordinal mark ("§ 1º" /
"§ 1o"), nothing else. "…" or "[...]" inside an excerpt marks a cut; each piece must
appear, in order.

An excerpt that is not verbatim is one of two kinds:

- **misquoted:** it carries a number or a negation ("não", "salvo"...) that its source
  does not: the kind of change that reverses or shifts a rule. The answer is not shown;
- **demoted:** anything else. In the first measurement (2026-12-16) every such excerpt
  was the model fitting the law's words into its sentence ("exigir" written "exija",
  "não podendo" written "não podem", "multa" written "multas"), none changed the rule.
  The excerpt loses its guillemets (`demote`) and is read as the model's own words, as
  in an answer without quotes, so the grounding check still reads it; whatever is shown
  between guillemets is always verbatim.

Only guillemets count: typographic quotes stay free for other uses (a term, a question's
words), so an answer from an earlier prompt is unaffected. Deterministic, no model call.
"""

import re
from dataclasses import dataclass

from legal_chat.corpus.schema import LegalChunk
from legal_chat.guardrails.citations import MARKER

QUOTE = re.compile(r"«([^«»]*)»")
# What must match even in an excerpt that is not verbatim: numbers, in digits or words
# (not "um", an article as often as a number), and the words that negate or make an
# exception.
KEY = re.compile(
    r"\d+|\b(?:dois|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez|quinze|vinte|"
    r"trinta|quarenta|sessenta|noventa|cem|cento|n[aã]o|nunca|nem|nenhum|nenhuma|salvo|"
    r"exceto|sem|vedad[oa]s?|proibid[oa]s?)\b",
    re.IGNORECASE,
)
CUT = re.compile(r"\s*(?:\[\s*(?:\.\.\.|…)\s*\]|\(\s*(?:\.\.\.|…)\s*\)|\.\.\.|…)\s*")
SENTENCE_END = re.compile(r"[.!?]\s")


@dataclass(frozen=True)
class QuoteCheck:
    quotes: int  # excerpts found
    verified: int  # of those, found word for word in their source
    misquoted: tuple[str, ...]  # not verbatim, with a number or negation the source lacks
    demoted: tuple[str, ...] = ()  # not verbatim otherwise: shown without guillemets

    @property
    def ok(self) -> bool:
        return not self.misquoted


def normalize(text: str) -> str:
    text = text.casefold().replace("º", "o").replace("ª", "a")
    text = re.sub(r"[‐-―−]", "-", text)  # every dash and the minus sign
    text = re.sub(r"[“”\"'‘’]", "", text)
    return re.sub(r"\s+", " ", text).strip(" ,;:.")


def is_open(text: str) -> bool:
    """A quote opened and not closed yet: the text cannot be checked at this point."""
    return text.rfind("«") > text.rfind("»")


def _keys_in(excerpt: str, source: str) -> bool:
    """Every number and negation of the excerpt is also in the source."""
    have = {k.casefold() for k in KEY.findall(source)}
    return all(k.casefold() in have for k in KEY.findall(normalize(excerpt)))


def demote(text: str, excerpts: tuple[str, ...]) -> str:
    """The text with the guillemets of these excerpts removed."""
    for excerpt in excerpts:
        text = text.replace(f"«{excerpt}»", excerpt)
    return text


def _found(excerpt: str, source: str) -> bool:
    pieces = [normalize(p) for p in CUT.split(excerpt)]
    at = 0
    for piece in (p for p in pieces if p):
        at = source.find(piece, at)
        if at < 0:
            return False
        at += len(piece)
    return any(pieces)


def check(answer: str, sent: list[str], chunks: dict[str, LegalChunk]) -> QuoteCheck:
    texts = {cid: normalize(chunks[cid].text) for cid in sent if cid in chunks}
    verified, misquoted, demoted, quotes = 0, [], [], 0
    for match in QUOTE.finditer(answer):
        quotes += 1
        excerpt = match.group(1)
        # the source it is attributed to: the first marker after it, in the same sentence
        rest = answer[match.end() :]
        stop = SENTENCE_END.search(rest)
        marker = MARKER.search(rest[: stop.start() + 1 if stop else len(rest)])
        cid = marker and (marker.group(1) or marker.group(2))
        candidates = [texts[cid]] if cid in texts else list(texts.values())
        if any(_found(excerpt, text) for text in candidates):
            verified += 1
        elif any(_keys_in(excerpt, text) for text in candidates):
            demoted.append(excerpt)
        else:
            misquoted.append(excerpt)
    return QuoteCheck(quotes, verified, tuple(misquoted), tuple(demoted))
