"""Question-time retrieval with the managed embedding model, BM25 as the fallback (ADR-0007).

`Semantic` is loaded once per Lambda instance; `Lookup` serves one question. The question
is embedded once, and that vector feeds both the input gate's topic check and the search.

If the embedding call fails (Bedrock down, a timeout, the budget kill switch denying the
call), the question still goes on: rule gate only, BM25 search, and the trace says so. A
question the rules refuse is never sent to the model.
"""

from collections.abc import Callable

from legal_chat.guardrails.scope import Decision, ScopeGate
from legal_chat.retrieval.base import Hit, Retriever
from legal_chat.retrieval.vector import VectorRetriever

EmbedQuery = Callable[[str], list[float]]
FALLBACK = "bm25"


class Semantic:
    def __init__(self, key: str, vectors: VectorRetriever, gate: ScopeGate,
                 bm25: Retriever, embed: EmbedQuery, depth: int = 10) -> None:  # fmt: skip
        self.key, self.vectors, self.gate = key, vectors, gate
        self.bm25, self.embed, self.depth = bm25, embed, depth

    def lookup(self) -> "Lookup":
        return Lookup(self)


class Lookup:
    """One question: `screen` embeds and gates, `search` reuses the ranking."""

    def __init__(self, semantic: Semantic) -> None:
        self.semantic = semantic
        self.retriever: str | None = None  # the model key, FALLBACK, or None if refused early
        self.error: str | None = None
        self.hits: list[Hit] | None = None

    def screen(self, question: str) -> Decision:
        s = self.semantic
        if refusal := s.gate.rules(question):
            return refusal
        try:
            vector = s.embed(question)
        except Exception as error:  # the client already retried; any failure means fallback
            self.retriever, self.error = FALLBACK, type(error).__name__
            return Decision(True)
        self.retriever = s.key
        self.hits = s.vectors.rank(vector, max(s.depth, 1))
        # The gate was calibrated on whole-article scores; parts only reorder the search.
        best = s.vectors.rank(vector, 1, parts=False)[0].score
        return s.gate.decide(question, s.gate.signals(vector, best))

    def search(self, question: str, k: int) -> list[Hit]:
        if self.hits is not None:
            return self.hits[:k]
        self.retriever = self.retriever or FALLBACK
        return self.semantic.bm25.search(question, k)

    def relevance(self, ids: list[str]) -> dict[str, float]:
        """The scores of those of these chunks the search returned (its `depth` hits, 10):
        a chunk further from the question has none. Empty after a fallback to BM25."""
        wanted = set(ids)
        return {hit.id: hit.score for hit in self.hits or [] if hit.id in wanted}

    def trace(self) -> dict:
        info: dict = {"retriever": self.retriever}
        if self.error:
            info["embed_error"] = self.error
        return info
