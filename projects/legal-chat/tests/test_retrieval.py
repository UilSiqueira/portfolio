"""Unit tests for the analyzer, BM25 and the eval metrics (synthetic data, offline)."""

from legal_chat.corpus.schema import LegalChunk
from legal_chat.evals.retrieval import regressions, score_row
from legal_chat.retrieval.bm25 import BM25Retriever
from legal_chat.retrieval.text import fold, tokens
from legal_chat.retrieval.vector import PART_WEIGHT, VectorRetriever


def chunk(chunk_id: str, text: str) -> LegalChunk:
    return LegalChunk(
        id=chunk_id, kind="article", norm="cdc", label=chunk_id, hierarchy=(), text=text,
        url="https://example.org", snapshot="test",
    )  # fmt: skip


def test_analyzer():
    assert fold("Devolução à Prestação") == "Devolucao a Prestacao"
    assert tokens("Art. 4º O consumidor") == ["art", "4", "consumidor"]
    # stopwords go, accents go after stemming, so both forms meet
    assert tokens("Posso devolver?") == ["devolv"]
    assert tokens("garantias", stem=False) == ["garantias"]
    assert tokens("garantias") == tokens("garantia")


def test_bm25_ranks_the_matching_chunk_first():
    retriever = BM25Retriever(
        [
            chunk("a", "O consumidor pode desistir do contrato no prazo de 7 dias."),
            chunk("b", "A publicidade enganosa é proibida."),
            chunk("c", "O fornecedor responde pelos vícios do produto."),
        ]
    )
    hits = retriever.search("posso desistir da compra?")
    assert hits[0].id == "a"
    assert retriever.search("receita de bolo") == []


def test_score_row():
    assert score_row(["x"], ["a", "x"]) == {"recall@5": 1.0, "recall@10": 1.0, "mrr": 0.5}
    assert score_row(["x", "y"], ["a", "b", "c", "d", "e", "x"]) == {
        "recall@5": 0.0,
        "recall@10": 0.5,
        "mrr": 1 / 6,
    }
    assert score_row(["x"], []) == {"recall@5": 0.0, "recall@10": 0.0, "mrr": 0.0}


def test_regressions_use_the_tolerance():
    baseline = {"bm25": {"recall@5": 0.60, "recall@10": 0.70, "mrr": 0.50}}
    ok = {"bm25": {"overall": {"recall@5": 0.56, "recall@10": 0.70, "mrr": 0.50}}}
    bad = {"bm25": {"overall": {"recall@5": 0.54, "recall@10": 0.70, "mrr": 0.50}}}
    assert regressions(ok, baseline) == []
    assert regressions(bad, baseline) == ["bm25 recall@5: 0.540 < baseline 0.600 - 0.05"]
    assert regressions({}, baseline) == ["bm25: variant missing"]


def test_vector_cache_round_trip(tmp_path):
    from legal_chat.embeddings.cache import VectorCache

    cache = VectorCache("m", directory=tmp_path)
    assert cache.missing(["a", "b", "a"]) == ["a", "b"]
    cache.save(["a", "b"], [[0.5, -0.25], [1.0, 0.0]], keep=["a"])  # "b" is not kept
    reloaded = VectorCache("m", directory=tmp_path)
    assert reloaded.get("a") == [0.5, -0.25]  # exact in float16
    assert reloaded.get("b") is None


def test_hybrid_rrf_rewards_agreement():
    from legal_chat.retrieval.base import Hit
    from legal_chat.retrieval.vector import HybridRetriever

    class Fixed:
        def __init__(self, ids):
            self.name, self.ids = "fixed", ids

        def search(self, query, k=10):
            return [Hit(i, 1.0) for i in self.ids[:k]]

    # "b" is second in both lists and beats "a", first in only one
    hybrid = HybridRetriever([Fixed(["a", "b"]), Fixed(["b", "d"])], name="h")
    assert [hit.id for hit in hybrid.search("q", k=3)] == ["b", "a", "d"]


def test_parts_split_paragraphs_and_caput_items():
    text = "Art. 1º Caput:\nI - um;\nII - dois.\n§ 1º Primeiro.\n§ 2º Segundo."
    article = chunk("cdc:art-1", text)
    parts = article.parts
    assert len(parts) == 4  # two items of the caput, then each paragraph
    assert all(part.startswith("cdc:art-1\nArt. 1º Caput:\n") for part in parts)
    assert parts[2].endswith("§ 1º Primeiro.")
    # an item after a paragraph stays in that paragraph's part
    with_items = chunk("cdc:art-2", "Art. 2º Caput.\n§ 1º Um:\nI - a;\nII - b.\n§ 2º Dois.")
    assert with_items.parts[0].endswith("§ 1º Um:\nI - a;\nII - b.")
    # one part only: nothing to add to the whole text
    assert chunk("cdc:art-3", "Art. 3º Caput.\nParágrafo único. Só um.").parts == []
    assert chunk("cdc:art-4", "Art. 4º Só o caput.").parts == []


def test_a_part_ranks_its_article_but_counts_a_little_less():
    a, b = chunk("cdc:art-1", "a"), chunk("cdc:art-2", "b")
    # whole texts: b is closer; a part of a is closer still
    retriever = VectorRetriever([a, b], [[0.5, 0.0], [0.8, 0.0]], None, "v",
                                [[[0.9, 0.0]], []])  # fmt: skip
    hits = retriever.rank([1.0, 0.0], 2)
    assert [hit.id for hit in hits] == ["cdc:art-1", "cdc:art-2"]
    assert hits[0].score == PART_WEIGHT * 0.9
    # the gate reads whole texts only
    assert retriever.rank([1.0, 0.0], 1, parts=False)[0].id == "cdc:art-2"
    # a part as close as another article's whole text does not outrank it
    tie = VectorRetriever([a, b], [[0.5, 0.0], [0.9, 0.0]], None, "v", [[[0.9, 0.0]], []])
    assert tie.rank([1.0, 0.0], 1)[0].id == "cdc:art-2"
