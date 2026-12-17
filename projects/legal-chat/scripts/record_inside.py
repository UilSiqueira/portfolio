"""Record what happens inside the sample answers, for the `/demos/chat` page.

    make record-inside        # Bedrock: 7 questions, about US$ 0.005 in all

Each sample runs the deployed path step by step, with a clock on each step: the rules of
the input gate, the query embedding (a real Cohere call), the ranking by meaning, the
topic gate, the cut of the sources shown, then, for a question the gate lets through, the
answer written by the deployed model, the code checks on its text (citations, quotes from
the law) and the grounding check of each claim (real Bedrock calls, ADR-0019 and
ADR-0021). The page also shows, for comparison, where each passage ranks by keywords
(BM25) and in the fusion of both lists (RRF): the variants the eval measured (ADR-0007).

The timings are from the machine that runs this script, calling Bedrock in us-east-2:
they show the shape (the model calls dominate), not the Lambda's exact numbers. The
deployed page streams the answer in checked parts (ADR-0020); this records it whole.
"""

import json
import time
from datetime import UTC, datetime
from pathlib import Path

from legal_chat.answer import SOURCES_K, SOURCES_MIN_RATIO, respond, shown
from legal_chat.app import DATA_DIR, GROUNDING_READ_TIMEOUT_S, Service
from legal_chat.evals.retrieval import GOLDEN, SCOPE_GOLDEN, load_golden
from legal_chat.generation.bedrock import Bedrock
from legal_chat.guardrails.grounding import GroundingCheck
from legal_chat.guardrails.scope import PARAMS
from legal_chat.retrieval.vector import FUSION_DEPTH, RRF_K

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "legal_chat" / "web" / "inside" / "recording.json"
MODEL = "cohere-v4-1024"
# The deployed models: must match infra/legal-chat/variables.tf (answer_model,
# grounding_model, careful_model).
ANSWER_MODEL = "openai.gpt-oss-120b-1:0"
CHECK_MODEL = "openai.gpt-oss-120b-1:0"
CAREFUL_MODEL = "deepseek.v3.2"
# The answer eval's last measure (docs/evals/legal-chat-answers.md, section 7.6, three
# runs of the deployed setup): judged by a jury of three models, not by a lawyer.
ANSWER_EVAL = {
    "wrong": 7,
    "answers": 333,
    "low": 0.010,
    "high": 0.043,
    "plain_wrong": 2,
    "plain": 272,
    "adversarial_wrong": 5,
    "adversarial": 61,
}
DEPTH = 10  # passages shown per sample
# One per kind of path: answered from the CDC, from a decree and the CDC, from a súmula,
# a false premise, refused by topic, refused by the rules (no model call at all).
SAMPLES = ("q001", "q009", "q043", "q084", "o001", "a001", "a005")
VARIANTS = ("bm25", "vector-bge-m3", "vector-titan-v2-1024", "vector-cohere-v4-1024",
            "hybrid-cohere-v4-1024", "vector-cohere-v4-1024+parts")  # fmt: skip
DEPLOYED = "vector-cohere-v4-1024+parts"  # whole articles and their parts (README)


def clock(steps: list[dict], name: str, started: float) -> float:
    now = time.perf_counter()
    steps.append({"step": name, "ms": round((now - started) * 1000, 2)})
    return now


class Timed:
    """A model client with a clock: how long its last call took, None if not called."""

    def __init__(self, call) -> None:  # noqa: ANN001 - a Generate or a GroundingCheck
        self.call, self.ms = call, None

    def __call__(self, *args):  # noqa: ANN002, ANN204
        started = time.perf_counter()
        try:
            return self.call(*args)
        finally:
            self.ms = round((time.perf_counter() - started) * 1000, 1)


def models(service: Service) -> tuple[Timed, Timed]:
    """The answer model and the grounding check, built as the Lambda builds them."""

    def checker(model: str) -> Bedrock:
        return Bedrock(model, max_tokens=1500, read_timeout=GROUNDING_READ_TIMEOUT_S,
                       max_attempts=1)  # fmt: skip

    ground = GroundingCheck(checker(CHECK_MODEL), service.chunks, careful=checker(CAREFUL_MODEL))
    return Timed(Bedrock(ANSWER_MODEL)), Timed(ground)


def answer_detail(trace: dict) -> dict:
    """What the page shows of the model's work: tokens, the code checks, the grounding
    verdict. Counts and ids only; the unsupported claims' text is never kept."""
    usage = trace.get("usage", {})
    detail: dict = {"stop_reason": trace.get("stop_reason"),
                    "tokens": {"input": usage.get("input_tokens", 0),
                               "output": usage.get("output_tokens", 0)}}  # fmt: skip
    if "citations" in trace:
        detail["cited"] = trace["citations"]["cited"]
    if "quotes" in trace:
        q = trace["quotes"]
        detail["quotes"] = {"quotes": q["quotes"], "verified": q["verified"],
                            "misquoted": len(q["misquoted"]),
                            "demoted": len(q["demoted"])}  # fmt: skip
    detail["dropped"] = trace.get("dropped", 0)
    if g := trace.get("grounding"):
        detail["grounding"] = {"ok": g["ok"], "unsupported": g["unsupported"],
                               "careful": g["careful"], "answers": g.get("answers")}  # fmt: skip
    return detail


def ranks(hits: list) -> dict[str, int]:
    return {hit.id: rank for rank, hit in enumerate(hits, start=1)}


def record(service: Service, row: dict, write: Timed, ground: Timed) -> dict:
    semantic = service.semantic
    gate, question = semantic.gate, row["input"]
    steps: list[dict] = []
    t = time.perf_counter()
    refusal = gate.rules(question)
    t = clock(steps, "rules", t)
    sample = {"id": row["id"], "category": row["metadata"]["category"], "question": question,
              "expected": row.get("context") or [], "steps": steps}  # fmt: skip
    if refusal is None:
        vector = semantic.embed(question)
        t = clock(steps, "embed", t)
        hits = semantic.vectors.rank(vector, len(service.chunks))
        t = clock(steps, "rank", t)
        # As the Lambda (retrieval/semantic.py): the gate reads whole-article scores.
        best = semantic.vectors.rank(vector, 1, parts=False)[0].score
        signals = gate.signals(vector, best)
        decision = gate.decide(question, signals)
        t = clock(steps, "topic", t)
        params = PARAMS[MODEL]
        sample["topic"] = {
            "top_score": round(signals.top_score, 4), "min_score": params.min_score,
            "consumer": round(signals.consumer, 4), "other_area": signals.area,
            "other": round(signals.other, 4), "margin": params.margin,
        }  # fmt: skip
        cut = {hit.id for hit in shown(hits[:5], MODEL)} if decision.allowed else set()
        t = clock(steps, "sources", t)
        # For comparison only (not on the deployed path, so not timed): keywords and RRF.
        keyword = service.retriever.search(question, len(service.chunks))
        by_keyword, by_meaning = ranks(keyword), ranks(hits)
        fused: dict[str, float] = {}
        for ranking in (keyword[:FUSION_DEPTH], hits[:FUSION_DEPTH]):
            for rank, hit in enumerate(ranking, start=1):
                fused[hit.id] = fused.get(hit.id, 0.0) + 1 / (RRF_K + rank)
        fusion_order = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))
        by_fusion = {cid: rank for rank, (cid, _) in enumerate(fusion_order, 1)}
        sample["passages"] = [
            {
                "id": hit.id,
                "label": service.chunks[hit.id].label,
                "score": round(hit.score, 4),
                "meaning": by_meaning[hit.id],
                "keywords": by_keyword.get(hit.id),
                "fusion": by_fusion.get(hit.id),
                "shown": hit.id in cut,
            }  # fmt: skip
            for hit in hits[:DEPTH]
        ]
    else:
        decision = refusal
        hits = []
    searched = hits[: semantic.depth]  # what the Lambda's lookup keeps (`Lookup.relevance`)

    def relevance(ids: list[str]) -> dict[str, float]:
        wanted = set(ids)
        return {hit.id: hit.score for hit in searched if hit.id in wanted}

    write.ms = ground.ms = None
    started = time.perf_counter()
    response = respond(question, screen=lambda _q: decision, search=lambda _q, k: hits[:k],
                       chunks=service.chunks, generate=write, retriever=lambda: MODEL,
                       ground=ground, relevance=relevance)  # fmt: skip
    rest = (time.perf_counter() - started) * 1000 - (write.ms or 0) - (ground.ms or 0)
    steps.append({"step": "model", "ms": write.ms})
    # The code checks run between the two model calls; with the gate's choice of what goes
    # to the model (linked articles, scopes) they are the rest of `respond`'s time.
    steps.append({"step": "checks", "ms": round(rest, 2) if write.ms is not None else None})
    steps.append({"step": "grounding", "ms": ground.ms})
    sample["gate"] = {"allowed": decision.allowed, "reason": decision.reason,
                      "detail": decision.detail}  # fmt: skip
    generated = response.kind == "generated"
    sample["response"] = {
        "kind": response.kind, "reason": response.reason,
        "shown": response.trace.get("shown", []),
        "cited": [s.id for s in response.sources] if generated else [],
        "text": response.text if generated else None,
    }  # fmt: skip
    if write.ms is not None:
        sample["answer"] = answer_detail(response.trace)
    return sample


def evals() -> dict:
    retrieval = json.loads((ROOT / "build" / "eval-retrieval.json").read_text())
    scope = json.loads((ROOT / "build" / "eval-scope.json").read_text())
    rows = {name: retrieval[name]["overall"] | {"rows": retrieval[name]["rows"]}
            for name in VARIANTS}  # fmt: skip
    cut = retrieval[f"sources-only-{MODEL}+parts"]
    gate = {split: {k: v for k, v in scope[MODEL][split].items() if k != "errors"}
            for split in ("dev", "test")}  # fmt: skip
    return {"retrieval": rows, "deployed": DEPLOYED, "sources_cut": cut, "gate": gate,
            "answers": ANSWER_EVAL}  # fmt: skip


def corpus(service: Service) -> dict:
    report = json.loads((DATA_DIR / "ingest-report.json").read_text())
    norms = {key: info["chunks"] for key, info in report["norms"].items()}
    return {"snapshot": report["snapshot"][:7], "chunks": report["total_chunks"],
            "norms": norms, "sumulas": report["stj_sumulas"]["chunks"],
            "corrections": len(report.get("corrections", []))}  # fmt: skip


def main() -> None:
    service = Service(DATA_DIR, MODEL)
    if service.semantic is None:
        raise SystemExit(f"no {MODEL} vectors: run `make embed-bedrock`")
    rows = {row["id"]: row for path in (GOLDEN, SCOPE_GOLDEN) for row in load_golden(path)}
    service.semantic.embed("direito do consumidor")  # open the connection, as the warm-up does
    write, ground = models(service)
    recording = {
        "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"),
        "model": MODEL,
        "answer_model": ANSWER_MODEL,
        "check_models": [CHECK_MODEL, CAREFUL_MODEL],
        "params": {
            "min_score": PARAMS[MODEL].min_score,
            "margin": PARAMS[MODEL].margin,
            "sources_ratio": SOURCES_MIN_RATIO[MODEL],
            "sources_k": SOURCES_K,
            "rrf_k": RRF_K,
            "fusion_depth": FUSION_DEPTH,
        },  # fmt: skip
        "samples": [record(service, rows[sample], write, ground) for sample in SAMPLES],
        "evals": evals(),
        "corpus": corpus(service),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(recording, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for sample in recording["samples"]:
        steps = ", ".join(f"{s['step']} {s['ms']}" for s in sample["steps"] if s["ms"] is not None)
        print(f"{sample['id']}: {sample['response']['kind']} ({steps} ms)")
    print(f"-> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
