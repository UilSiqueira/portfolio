"""Vector (meaning) search and the hybrid fusion with BM25.

Exact search: with ~200 chunks, a dot product against every chunk is fast enough even in
plain Python, and has 100% recall by definition.
"""

from collections.abc import Callable

from legal_chat.corpus.schema import LegalChunk
from legal_chat.retrieval.base import Hit, Retriever

Embed = Callable[[str], list[float]]
RRF_K = 60  # the usual constant from the RRF paper; dampens the weight of the top ranks
FUSION_DEPTH = 50
# A part counts a little less than the whole article: at 1.0 a part of a neighbouring
# article could outrank the article that answers the question (golden set, eval doc).
PART_WEIGHT = 0.98


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class VectorRetriever:
    def __init__(self, chunks: list[LegalChunk], chunk_vectors: list[list[float]],
                 embed_query: Embed | None, name: str,
                 part_vectors: list[list[list[float]]] | None = None) -> None:  # fmt: skip
        """`embed_query` None: the caller embeds the query itself and calls `rank`.

        `part_vectors`, one list per chunk (`LegalChunk.parts`): a chunk then scores the
        best of its whole text and PART_WEIGHT times its parts (parent-child retrieval)."""
        self.name = name
        self.ids = [chunk.id for chunk in chunks]
        self.vectors = chunk_vectors
        self.parts = part_vectors
        self.embed_query = embed_query

    def search(self, query: str, k: int = 10) -> list[Hit]:
        if self.embed_query is None:
            raise TypeError(f"{self.name} has no query embedder; call rank()")
        return self.rank(self.embed_query(query), k)

    def rank(self, query_vector: list[float], k: int = 10, parts: bool = True) -> list[Hit]:
        """The k chunks closest to an already embedded query, best first; `parts` False
        scores the whole texts only (what the input gate was calibrated on)."""
        q = query_vector
        scores = [_dot(q, v) for v in self.vectors]
        if parts and self.parts:
            scores = [max([score, *(PART_WEIGHT * _dot(q, v) for v in vectors)])
                      for score, vectors in zip(scores, self.parts, strict=True)]  # fmt: skip
        hits = [Hit(cid, score) for cid, score in zip(self.ids, scores, strict=True)]
        hits.sort(key=lambda hit: (-hit.score, hit.id))
        return hits[:k]


class HybridRetriever:
    """Reciprocal Rank Fusion: score = sum of 1 / (RRF_K + rank) over the lists."""

    def __init__(self, retrievers: list[Retriever], name: str) -> None:
        self.name = name
        self.retrievers = retrievers

    def search(self, query: str, k: int = 10) -> list[Hit]:
        scores: dict[str, float] = {}
        for retriever in self.retrievers:
            for rank, hit in enumerate(retriever.search(query, k=FUSION_DEPTH), start=1):
                scores[hit.id] = scores.get(hit.id, 0.0) + 1 / (RRF_K + rank)
        hits = [Hit(cid, score) for cid, score in scores.items()]
        hits.sort(key=lambda hit: (-hit.score, hit.id))
        return hits[:k]
