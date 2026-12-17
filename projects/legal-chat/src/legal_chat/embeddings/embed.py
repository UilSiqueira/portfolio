"""Fill the vector cache for the chunks and the golden questions (`make embed`).

Runs the model only for texts whose hash is not cached yet, and drops vectors of texts
that no longer exist. Commit `evals/vectors/` afterwards: CI reads it.

    python -m legal_chat.embeddings.embed bge-m3            # local model (make model first)
    python -m legal_chat.embeddings.embed titan-v2-1024     # Bedrock (AWS_PROFILE=portfolio)
    python -m legal_chat.embeddings.embed cohere-v4-1536    # Bedrock, AWS Marketplace billing
"""

import sys
import time

from legal_chat.corpus.build import build_chunks
from legal_chat.embeddings.bedrock import BEDROCK_MODELS
from legal_chat.embeddings.cache import VectorCache
from legal_chat.embeddings.models import MODELS

ALL_KEYS = [*MODELS, *BEDROCK_MODELS]


def texts_to_embed() -> dict[str, list[str]]:
    """Texts by role: the chunks are passages; questions and gate anchors are queries
    (anchors are compared with questions, a symmetric match)."""
    from legal_chat.evals.retrieval import ADVERSARIAL, DECISION, GOLDEN, SCOPE_GOLDEN, load_golden
    from legal_chat.guardrails.scope import anchor_texts

    chunks, _ = build_chunks()
    golden = (GOLDEN, SCOPE_GOLDEN, ADVERSARIAL, DECISION)
    questions = [row["input"] for path in golden for row in load_golden(path)]
    return {
        "passage": [chunk.context_text for chunk in chunks]
        + [part for chunk in chunks for part in chunk.parts],
        "query": questions + anchor_texts(),
    }


def make_embedder(key: str):
    if key in BEDROCK_MODELS:
        from legal_chat.embeddings.bedrock import make_bedrock_embedder

        return make_bedrock_embedder(key)
    from legal_chat.embeddings.local import LocalEmbedder

    return LocalEmbedder(MODELS[key])


def main(argv: list[str]) -> int:
    by_role = texts_to_embed()
    every = [text for texts in by_role.values() for text in texts]
    for key in argv or list(MODELS):  # Bedrock only when asked: a paid API
        if key not in ALL_KEYS:
            raise SystemExit(f"unknown model {key!r}; one of {ALL_KEYS}")
        cache = VectorCache(key)
        todo, vectors = [], []
        embedder = None
        for role, texts in by_role.items():
            missing = cache.missing(texts)
            if not missing:
                continue
            embedder = embedder or make_embedder(key)
            started = time.perf_counter()
            vectors += embedder.embed(missing, role=role)
            todo += missing
            elapsed = time.perf_counter() - started
            print(f"{key}: embedded {len(missing)} {role} texts in {elapsed:.1f}s")
        cache.save(todo, vectors, keep=every)
        print(f"{key}: {len(every)} vectors -> {cache.path.name}")
        if embedder is not None and hasattr(embedder, "input_tokens"):
            print(f"{key}: {embedder.input_tokens} input tokens billed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
