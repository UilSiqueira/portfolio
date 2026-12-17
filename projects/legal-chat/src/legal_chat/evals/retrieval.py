"""Retrieval eval on the golden set (`make eval`). Offline: no model or network calls;
vector variants read the committed cache in `evals/vectors/` (filled by `make embed`).

For each retriever variant it reports recall@5, recall@10 and MRR overall and per
category. It also measures the sources the app shows in "sources only" mode, for each
retriever the app runs (Cohere, and BM25 as its fallback) with that retriever's cut in
`answer.shown`: coverage (an expected source is shown) and precision. It fails
when a metric drops more than the tolerance below `evals/baseline.json`.
The targets from the eval plan (docs/evals/legal-chat-retrieval.md) are reported, not
enforced, until the hybrid search exists.

    python -m legal_chat.evals.retrieval                    # run and compare
    python -m legal_chat.evals.retrieval --update-baseline  # accept the current numbers
"""

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from legal_chat.answer import shown
from legal_chat.corpus.build import BUILD_DIR, build_chunks
from legal_chat.embeddings.bedrock import BEDROCK_MODELS
from legal_chat.embeddings.cache import VectorCache
from legal_chat.embeddings.models import MODELS
from legal_chat.retrieval.base import Retriever
from legal_chat.retrieval.bm25 import BM25Retriever
from legal_chat.retrieval.text import analyzer
from legal_chat.retrieval.vector import HybridRetriever, VectorRetriever

PROJECT_DIR = Path(__file__).resolve().parents[3]
GOLDEN = PROJECT_DIR / "evals" / "golden" / "retrieval-v1.jsonl"
SCOPE_GOLDEN = PROJECT_DIR / "evals" / "golden" / "scope-v1.jsonl"
# Mixed questions (a real question plus an instruction) and "is it my right?" questions,
# for the answer eval only (`evals/answers.py --set adversarial`).
ADVERSARIAL = PROJECT_DIR / "evals" / "golden" / "answers-adversarial-v1.jsonl"
DECISION = PROJECT_DIR / "evals" / "golden" / "answers-decision-v1.jsonl"
BASELINE = PROJECT_DIR / "evals" / "baseline.json"
REPORT = BUILD_DIR / "eval-retrieval.json"

METRICS = ("recall@5", "recall@10", "mrr")
TARGETS = {"recall@5": 0.80, "recall@10": 0.85, "mrr": 0.70}
TOLERANCE = 0.05
DEPTH = 10
# Report name -> (variant, key of its cut in answer.SOURCES_MIN_RATIO): the retrievers the
# app runs ("+parts", with BM25 as the fallback), and the whole-article vector search kept
# for comparison. "sources-only" keeps its name (BM25) so the baseline history stays
# comparable.
SOURCES = {
    "sources-only": ("bm25", "bm25"),
    "sources-only-cohere-v4-1024": ("vector-cohere-v4-1024", "cohere-v4-1024"),
    "sources-only-cohere-v4-1024+parts": ("vector-cohere-v4-1024+parts", "cohere-v4-1024"),
}


def load_golden(path: Path = GOLDEN) -> list[dict]:
    with path.open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines if line.strip()]


def _cached(cache: VectorCache):
    def lookup(text: str) -> list[float]:
        vector = cache.get(text)
        if vector is None:
            raise SystemExit(f"{cache.path.name}: no vector for {text[:60]!r}; run `make embed`")
        return vector

    return lookup


def variants() -> list[Retriever]:
    chunks, _ = build_chunks()
    bm25 = BM25Retriever(chunks, analyzer(stem=True), name="bm25")
    found: list[Retriever] = [bm25, BM25Retriever(chunks, analyzer(stem=False), name="bm25-nostem")]
    for key in [*MODELS, *BEDROCK_MODELS]:
        cache = VectorCache(key)
        if not cache.path.exists():
            continue  # the model was never embedded; its variants are simply absent
        lookup = _cached(cache)
        vector = VectorRetriever(
            chunks, [lookup(c.context_text) for c in chunks], lookup, name=f"vector-{key}"
        )
        found += [vector, HybridRetriever([bm25, vector], name=f"hybrid-{key}")]
        texts = [part for c in chunks for part in c.parts]
        if texts and all(cache.get(t) is not None for t in texts):
            parts = [[lookup(t) for t in c.parts] for c in chunks]
            found.append(VectorRetriever(chunks, vector.vectors, lookup, f"vector-{key}+parts",
                                         parts))  # fmt: skip
    return found


def score_row(expected: list[str], ranked: list[str]) -> dict[str, float]:
    found = {cid: ranked.index(cid) + 1 for cid in expected if cid in ranked}
    return {
        "recall@5": sum(rank <= 5 for rank in found.values()) / len(expected),
        "recall@10": len(found) / len(expected),
        "mrr": 1 / min(found.values()) if found else 0.0,
    }


def _mean(rows: list[dict[str, float]]) -> dict[str, float]:
    return {m: round(statistics.fmean(row[m] for row in rows), 4) for m in METRICS}


def evaluate(retriever: Retriever, golden: list[dict]) -> dict:
    scored, by_category = [], defaultdict(list)
    top_scores = {"in_scope": [], "no_context": []}
    misses = []
    for row in golden:
        hits = retriever.search(row["input"], k=DEPTH)
        top = hits[0].score if hits else 0.0
        if not row["context"]:
            top_scores["no_context"].append(top)
            continue
        top_scores["in_scope"].append(top)
        ranked = [hit.id for hit in hits]
        result = score_row(row["context"], ranked)
        scored.append(result)
        by_category[row["metadata"]["category"]].append(result)
        if result["recall@5"] < 1:
            misses.append({"id": row["id"], "expected": row["context"], "top5": ranked[:5]})
    return {
        "overall": _mean(scored),
        "rows": len(scored),
        "by_category": {
            cat: _mean(rows) | {"rows": len(rows)} for cat, rows in by_category.items()
        },
        # For the refusal threshold: how the best score separates the two groups.
        "top_score_median": {
            group: round(statistics.median(values), 3) if values else None
            for group, values in top_scores.items()
        },
        "misses_at_5": misses,
    }


def sources_only(retriever: Retriever, golden: list[dict], cut: str) -> dict[str, float]:
    """What the user sees without a model: the cut sources (`answer.shown`)."""
    rows = [row for row in golden if row["context"]]
    count = precision = coverage = 0.0
    for row in rows:
        ids = [hit.id for hit in shown(retriever.search(row["input"], k=DEPTH), cut)]
        expected = set(row["context"])
        count += len(ids)
        precision += sum(cid in expected for cid in ids) / len(ids) if ids else 0.0
        coverage += any(cid in expected for cid in ids)
    n = len(rows)
    return {
        "coverage": round(coverage / n, 4),
        "precision": round(precision / n, 4),
        "avg_shown": round(count / n, 2),  # reported, not gated: fewer is not always better
    }


def regressions(results: dict, baseline: dict) -> list[str]:
    problems = []
    for name, metrics in baseline.items():
        if name not in results:
            problems.append(f"{name}: variant missing")
            continue
        for metric, before in metrics.items():
            now = results[name]["overall"][metric]
            if now < before - TOLERANCE:
                problems.append(f"{name} {metric}: {now:.3f} < baseline {before:.3f} - {TOLERANCE}")
    return problems


def _table(results: dict) -> str:
    lines = [f"{'variant':<14}" + "".join(f"{m:>11}" for m in METRICS)]
    for name, result in results.items():
        lines.append(f"{name:<14}" + "".join(f"{result['overall'][m]:>11.3f}" for m in METRICS))
    lines.append(f"{'target':<14}" + "".join(f"{TARGETS[m]:>11.2f}" for m in METRICS))
    first = next(iter(results.values()))
    lines.append(f"\nper category ({next(iter(results))}):")
    for cat, metrics in sorted(first["by_category"].items()):
        values = "".join(f"{metrics[m]:>11.3f}" for m in METRICS)
        lines.append(f"  {cat:<14}{values}   ({metrics['rows']} rows)")
    return "\n".join(lines)


def _gated(results: dict, sources: dict[str, dict]) -> dict:
    """What the baseline holds and the gate compares: the variants plus "sources-only*"."""
    gated = {
        name: {"overall": {"coverage": m["coverage"], "precision": m["precision"]}}
        for name, m in sources.items()
    }
    return results | gated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args(argv)

    golden = load_golden()
    found = variants()
    results = {retriever.name: evaluate(retriever, golden) for retriever in found}
    by_name = {retriever.name: retriever for retriever in found}
    sources = {
        name: sources_only(by_name[variant], golden, cut)
        for name, (variant, cut) in SOURCES.items()
        if variant in by_name
    }
    BUILD_DIR.mkdir(exist_ok=True)
    report = results | sources
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(_table(results))
    for name, m in sources.items():
        print(
            f"\n{name} (cut in answer.shown): coverage {m['coverage']:.3f}, "
            f"precision {m['precision']:.3f}, {m['avg_shown']:.2f} shown on average"
        )
    print(f"\nreport -> {REPORT.relative_to(PROJECT_DIR)}")

    if args.update_baseline:
        baseline = {name: result["overall"] for name, result in _gated(results, sources).items()}
        BASELINE.write_text(json.dumps(baseline, indent=2) + "\n")
        print(f"baseline updated -> {BASELINE.relative_to(PROJECT_DIR)}")
        return 0
    if not BASELINE.exists():
        print("no baseline yet: run with --update-baseline", file=sys.stderr)
        return 1
    problems = regressions(_gated(results, sources), json.loads(BASELINE.read_text()))
    for problem in problems:
        print(f"REGRESSION {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
