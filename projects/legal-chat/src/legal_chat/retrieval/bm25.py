"""BM25 keyword search in memory. With ~200 chunks an exact scan takes well under a
millisecond, so there is no index structure beyond the postings.

This is the keyword half of the hybrid search and the baseline the eval compares the
other variants against.
"""

import math
from collections import Counter

from legal_chat.corpus.schema import LegalChunk
from legal_chat.retrieval.base import Hit
from legal_chat.retrieval.text import Analyzer, analyzer


class BM25Retriever:
    def __init__(
        self,
        chunks: list[LegalChunk],
        analyze: Analyzer | None = None,
        name: str = "bm25",
        k1: float = 1.2,
        b: float = 0.75,
    ) -> None:
        self.name = name
        self.k1, self.b = k1, b
        self.analyze = analyze or analyzer()
        self.ids = [chunk.id for chunk in chunks]
        # Index the hierarchy path and the label too: "Das práticas abusivas" helps.
        self.term_freqs = [Counter(self.analyze(chunk.context_text)) for chunk in chunks]
        self.lengths = [sum(tf.values()) for tf in self.term_freqs]
        self.avg_length = sum(self.lengths) / len(self.lengths)
        doc_freq = Counter(term for tf in self.term_freqs for term in tf)
        n = len(chunks)
        self.idf = {t: math.log(1 + (n - df + 0.5) / (df + 0.5)) for t, df in doc_freq.items()}

    def search(self, query: str, k: int = 10) -> list[Hit]:
        terms = [t for t in dict.fromkeys(self.analyze(query)) if t in self.idf]
        scores = []
        for i, tf in enumerate(self.term_freqs):
            norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_length)
            score = sum(
                self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + norm) for t in terms if t in tf
            )
            if score > 0:
                scores.append(Hit(self.ids[i], score))
        scores.sort(key=lambda hit: (-hit.score, hit.id))
        return scores[:k]
