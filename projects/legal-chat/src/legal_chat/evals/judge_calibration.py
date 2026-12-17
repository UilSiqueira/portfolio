"""Calibrate the answer eval's judge against the author's labels (llm-judge-calibration).

The judge (`evals/answers.py`, Mistral Large 3, binary: correct, faithful, general) has
only ever been trusted on faith. This measures it: the author labels a sample of answers
with the same three criteria, blind to the model and to the judge's verdict, and the
judge's verdicts are compared with those labels (TPR: the judge passes what the author
passes; TNR: it fails what the author fails).

    python -m legal_chat.evals.judge_calibration sample   # evals/judge/answers-v1.jsonl
    python -m legal_chat.evals.judge_calibration page     # build/judge-labels.html
    python -m legal_chat.evals.judge_calibration report --labels ~/Downloads/labels-v1.json

**Sample.** The judge fails few answers (74 of 769 on 2026-12-14), so a plain random
sample would hold too few failures to measure TNR. The sample is stratified on the judge's
verdict: every answer it failed on "faithful" (10), 20 of the others it failed, 30 it
passed. Each answer carries the weight of its stratum (population / sampled), so the
weighted rates estimate the judge on all answers, not on the sample.

**Split** (seeded): train 10 (few-shot examples, if the prompt changes), dev 25 (iterate
on the prompt), test 25 (the final number; never used to iterate).

The labels are the author's, who has no legal background: they count as "reviewed by the
author", not by a lawyer.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from legal_chat.corpus.build import BUILD_DIR
from legal_chat.evals.retrieval import GOLDEN, PROJECT_DIR, load_golden
from legal_chat.generation.prompt import NO_BASIS
from legal_chat.guardrails.grounding import SCOPE, check_input, parse_verdict  # noqa: F401

CRITERIA = ("correct", "faithful", "general")
RUNS = (BUILD_DIR / "eval-answers.json", BUILD_DIR / "eval-answers-gpt.json")
SET_DIR = PROJECT_DIR / "evals" / "judge"
ANSWERS = SET_DIR / "answers-v1.jsonl"
LABELS = SET_DIR / "labels-v1.json"
PAGE = BUILD_DIR / "judge-labels.html"
TEMPLATE = Path(__file__).with_name("judge_labels.html")
SEED = 20261215
# Stratum -> how many to sample (None: all of them).
STRATA = {"faithful-fail": None, "other-fail": 20, "pass": 30}
SPLITS = (("train", 10), ("dev", 25), ("test", 25))
# Re-judging with a new prompt: Mistral Large 3, the first judge of the answer eval's jury.
JUDGE_MODEL = "mistral.mistral-large-3-675b-instruct"


def _stratum(judge: dict) -> str:
    if judge.get("faithful") is False:
        return "faithful-fail"
    return "other-fail" if any(judge.get(c) is False for c in CRITERIA) else "pass"


def sample(runs: tuple[Path, ...] = RUNS, out: Path = ANSWERS) -> list[dict]:
    golden = {row["id"]: row for row in load_golden(GOLDEN)}
    population: dict[str, list[dict]] = {name: [] for name in STRATA}
    for run in runs:
        for model, data in json.loads(run.read_text(encoding="utf-8"))["models"].items():
            for row in data["rows"]:
                judge = row.get("judge") or {}
                if row["kind"] != "generated" or "error" in judge or len(judge) < 3:
                    continue
                population[_stratum(judge)].append({"model": model, **row})
    rng = random.Random(SEED)
    items = []
    for name, wanted in STRATA.items():
        pool = sorted(population[name], key=lambda r: (r["model"], r["id"]))
        chosen = pool if wanted is None else rng.sample(pool, min(wanted, len(pool)))
        weight = len(pool) / len(chosen)
        for row in chosen:
            gold = golden[row["id"]]
            items.append({
                "question_id": row["id"], "model": row["model"], "stratum": name,
                "weight": round(weight, 4), "question": gold["input"],
                "reference": gold["expected_output"], "answer": row["text"],
                "cited": row["cited"], "expected": row["expected"],
                "judge": {c: row["judge"][c] for c in CRITERIA},
            })  # fmt: skip
    rng.shuffle(items)  # strata mixed in the labeling order
    splits = [name for name, size in SPLITS for _ in range(size)]
    order = list(range(len(items)))
    rng.shuffle(order)
    for position, index in enumerate(order):
        items[index]["split"] = splits[position] if position < len(splits) else "test"
    for number, item in enumerate(items, 1):
        item["item"] = f"a{number:02d}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "".join(json.dumps({"item": i.pop("item"), **i}, ensure_ascii=False) + "\n" for i in items),
        encoding="utf-8",
    )
    return items


def load_items(path: Path = ANSWERS) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _chunks() -> dict[str, dict]:
    lines = (BUILD_DIR / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
    return {c["id"]: c for c in map(json.loads, filter(None, lines))}


def disagreements(labels_path: Path, items_path: Path = ANSWERS) -> list[str]:
    """Items where the judge and these labels differ on any criterion."""
    labels = json.loads(labels_path.read_text(encoding="utf-8"))["labels"]

    def differs(item: dict) -> bool:
        mine = labels.get(item["item"], {})
        return any(item["judge"][c] != mine.get(c) for c in CRITERIA)

    return [i["item"] for i in load_items(items_path) if differs(i)]


def page(items_path: Path = ANSWERS, out: Path = PAGE, only: list[str] | None = None) -> Path:
    chunks = _chunks()
    blind = []
    for item in load_items(items_path):  # no model, stratum, weight or judge verdict
        if only is not None and item["item"] not in only:
            continue
        ids = list(dict.fromkeys(item["cited"] + item["expected"]))
        blind.append({
            "item": item["item"], "question": item["question"],
            "reference": item["reference"], "answer": item["answer"],
            "sources": [{"id": i, "label": chunks[i]["label"], "text": chunks[i]["text"],
                         "cited": i in item["cited"]} for i in ids if i in chunks],
        })  # fmt: skip
    data = json.dumps(blind, ensure_ascii=False).replace("</", "<\\/")
    out.write_text(TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", data), encoding="utf-8")
    return out


def _rates(rows: list[tuple[bool, bool, float]]) -> dict:
    """rows: (human, judge, weight). Weighted TPR and TNR, with the raw counts."""
    pos = [(j, w) for h, j, w in rows if h]
    neg = [(j, w) for h, j, w in rows if not h]

    def share(group, want):
        total = sum(w for _, w in group)
        return round(sum(w for j, w in group if j is want) / total, 3) if total else None

    return {"tpr": share(pos, True), "tnr": share(neg, False),
            "human_pass": len(pos), "human_fail": len(neg),
            "agree": sum(h == j for h, j, _ in rows), "n": len(rows)}  # fmt: skip


def report(labels_path: Path, items_path: Path = ANSWERS) -> dict:
    labels = json.loads(labels_path.read_text(encoding="utf-8"))["labels"]
    items = {i["item"]: i for i in load_items(items_path)}
    result: dict = {}
    for split in ("dev", "test", "all"):
        chosen = [i for i in items.values() if split == "all" or i["split"] == split]
        result[split] = {}
        for c in CRITERIA:
            rows = [(labels[i["item"]][c], i["judge"][c], i["weight"]) for i in chosen
                    if isinstance(labels.get(i["item"], {}).get(c), bool)]  # fmt: skip
            result[split][c] = _rates(rows)
    result["labeled"] = sum(all(isinstance(v.get(c), bool) for c in CRITERIA)
                            for v in labels.values())  # fmt: skip
    result["items"] = len(items)
    return result


def judge_input(item: dict, chunks: dict[str, dict]) -> str:
    """What a single-criterion judge sees, as the app's grounding check does: the cited
    texts, the other texts retrieved for the question (the golden chunks stand in for them),
    the scope article of each decree among them, the question and the answer."""

    def text(chunk_id: str) -> str | None:
        return chunks[chunk_id]["text"] if chunk_id in chunks else None

    return check_input(item["question"], item["answer"], item["cited"], item["expected"], text)


def marked_no_basis(answer: str) -> bool:
    """An answer with content and the SEM_BASE marker: the app shows only the sources for
    it (answer.py), and the labels count it as unfaithful."""
    return NO_BASIS in answer and answer.strip() != NO_BASIS


def rejudge(prompt_path: Path, split: str, criterion: str = "faithful",
            labels_path: Path = LABELS, generate=None) -> dict:  # fmt: skip
    """Run a single-criterion judge prompt on one split and compare it with the labels and
    with the eval's judge (v1) on the same answers."""
    if generate is None:
        from legal_chat.generation.bedrock import Bedrock

        generate = Bedrock(JUDGE_MODEL, max_tokens=2000)
    system = prompt_path.read_text(encoding="utf-8")
    chunks = _chunks()
    labels = json.loads(labels_path.read_text(encoding="utf-8"))["labels"]
    items = [i for i in load_items() if split == "all" or i["split"] == split]

    def one(item: dict) -> dict:
        try:
            verdict, data = parse_verdict(generate(system, judge_input(item, chunks)).text,
                                          criterion)  # fmt: skip
        except Exception as error:  # a failed call leaves the item out, reported
            verdict, data = None, {"error": type(error).__name__}
        if criterion == "faithful" and marked_no_basis(item["answer"]):
            verdict = False  # the answer says it has no basis, then asserts anyway
        return {"item": item["item"], "verdict": verdict, "v1": item["judge"][criterion],
                "label": labels[item["item"]][criterion], "weight": item["weight"],
                "claims": data.get("claims"), "error": data.get("error")}  # fmt: skip

    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(one, items))
    judged = [r for r in rows if r["verdict"] is not None]
    return {
        "prompt": prompt_path.name, "split": split, "criterion": criterion,
        "new": _rates([(r["label"], r["verdict"], r["weight"]) for r in judged]),
        "v1": _rates([(r["label"], r["v1"], r["weight"]) for r in judged]),
        "unjudged": [r["item"] for r in rows if r["verdict"] is None],
        "rows": rows,
    }  # fmt: skip


def merge(base_path: Path, review_path: Path, out: Path = LABELS) -> dict:
    """The base labels (Claude's), with the author's labels on the items they reviewed."""
    base = json.loads(base_path.read_text(encoding="utf-8"))
    review = json.loads(review_path.read_text(encoding="utf-8"))["labels"]
    labels = {k: {**v, "by": base["labeler"]} for k, v in base["labels"].items()}
    reviewed = [k for k, v in review.items() if all(isinstance(v.get(c), bool) for c in CRITERIA)]
    for k in reviewed:
        labels[k] = {**{c: review[k][c] for c in CRITERIA}, "by": "author",
                     "note": review[k].get("note", ""), "base": base["labels"].get(k)}  # fmt: skip
    merged = {
        "version": base.get("version", "v1"),
        "labeler": f"{base['labeler']}, blind; the author re-labeled, blind, the {len(reviewed)} "
                   "items where it and the judge disagreed",
        "labels": labels,
    }  # fmt: skip
    out.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
    return merged


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sample", help=f"write {ANSWERS.relative_to(PROJECT_DIR)}")
    pg = sub.add_parser("page", help=f"write {PAGE.relative_to(PROJECT_DIR)}")
    pg.add_argument(
        "--disagree-with", type=Path, help="only the items these labels and the judge differ on"
    )
    rj = sub.add_parser("rejudge", help="a judge prompt on one split, against the labels (Bedrock)")
    rj.add_argument("--prompt", type=Path, required=True)
    rj.add_argument("--split", choices=("train", "dev", "test", "all"), required=True)
    rj.add_argument("--criterion", choices=CRITERIA, default="faithful")
    mg = sub.add_parser("merge", help=f"base labels plus the author's review -> {LABELS.name}")
    mg.add_argument("--base", type=Path, required=True)
    mg.add_argument("--review", type=Path, required=True)
    rep = sub.add_parser("report", help="TPR and TNR per criterion and split")
    copied_to = LABELS.relative_to(PROJECT_DIR)
    rep.add_argument("--labels", type=Path, default=LABELS,
                     help=f"in evals/judge/, or an export (copied to {copied_to})")  # fmt: skip
    args = parser.parse_args(argv)
    if args.command == "sample":
        items = sample()
        counts = {s: sum(i["stratum"] == s for i in items) for s in STRATA}
        print(f"{len(items)} answers -> {ANSWERS} {counts}")
    elif args.command == "page":
        only = disagreements(args.disagree_with) if args.disagree_with else None
        out = page(only=only)
        print(f"{len(only) if only is not None else 'all'} answers; open {out} in a browser")
    elif args.command == "rejudge":
        result = rejudge(args.prompt, args.split, args.criterion)
        out = BUILD_DIR / f"rejudge-{args.prompt.stem}-{args.split}.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        for name in ("v1", "new"):
            r = result[name]
            print(f"{name:3} {args.criterion} {args.split}: TPR {r['tpr']}  TNR {r['tnr']}  "
                  f"agree {r['agree']}/{r['n']}")  # fmt: skip
        if result["unjudged"]:
            print(f"unjudged: {result['unjudged']}")
        print(f"claims per answer: {out}")
    elif args.command == "merge":
        merged = merge(args.base.expanduser(), args.review.expanduser())
        print(f"{LABELS}: {merged['labeler']}")
    else:
        labels = args.labels.expanduser().resolve()
        if labels.parent != SET_DIR.resolve():  # an export from the page: keep the author's copy
            shutil.copyfile(labels, LABELS)
            labels = LABELS
        result = report(labels)
        print(f"labeled {result['labeled']} of {result['items']}")
        for split in ("dev", "test", "all"):
            for c in CRITERIA:
                r = result[split][c]
                print(f"{split:5} {c:9} TPR {r['tpr']}  TNR {r['tnr']}  "
                      f"(labels: {r['human_pass']} pass, {r['human_fail']} fail; "
                      f"agree {r['agree']}/{r['n']})")  # fmt: skip


if __name__ == "__main__":
    main()
