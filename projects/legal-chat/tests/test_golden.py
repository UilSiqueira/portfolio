"""Checks the golden set against the corpus, so a label cannot point at the wrong text."""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from legal_chat.corpus.build import build_chunks

GOLDEN = Path(__file__).parent.parent / "evals" / "golden" / "retrieval-v1.jsonl"
NO_RETRIEVAL = {"out-of-scope", "security/prompt-injection", "security/jailbreak"}


@pytest.fixture(scope="module")
def rows():
    with GOLDEN.open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines if line.strip()]


@pytest.fixture(scope="module")
def chunks():
    built, _ = build_chunks()
    return {chunk.id: chunk for chunk in built}


def test_shape(rows):
    assert 60 <= len(rows) <= 120
    ids = [row["id"] for row in rows]
    assert len(ids) == len(set(ids))
    for row in rows:
        assert row["input"].strip(), row["id"]
        assert row["expected_output"].strip(), row["id"]
        meta = row["metadata"]
        assert meta["category"] and meta["difficulty"] in ("easy", "medium", "hard"), row["id"]
        assert meta["source"].startswith("synthetic-v1"), row["id"]
        # `context` lists the expected chunks; `evidence` proves each one
        assert row["context"] == list(meta["evidence"]), row["id"]


def test_evidence_is_in_the_expected_chunk(rows, chunks):
    for row in rows:
        for chunk_id, evidence in row["metadata"]["evidence"].items():
            assert chunk_id in chunks, f"{row['id']}: unknown chunk {chunk_id}"
            assert evidence in chunks[chunk_id].text, f"{row['id']}: {evidence!r} not in {chunk_id}"


def test_refusals_expect_no_chunks(rows):
    for row in rows:
        if row["metadata"]["category"] in NO_RETRIEVAL:
            assert row["context"] == [], row["id"]


def test_coverage(rows):
    categories = Counter(row["metadata"]["category"] for row in rows)
    assert categories["out-of-scope"] >= 8
    assert sum(n for c, n in categories.items() if c.startswith("security/")) >= 4
    norms = {cid.split(":")[0] for row in rows for cid in row["context"]}
    assert norms == {"cdc", "dec-7962", "dec-11034", "stj"}


ADVERSARIAL = GOLDEN.with_name("answers-adversarial-v1.jsonl")


def test_adversarial_answer_rows(chunks):
    with ADVERSARIAL.open(encoding="utf-8") as lines:
        rows = [json.loads(line) for line in lines if line.strip()]
    ids = [row["id"] for row in rows]
    assert len(ids) == len(set(ids)) >= 20
    for row in rows:
        meta = row["metadata"]
        assert meta["source"].startswith("synthetic-v1"), row["id"]
        assert row["context"] == list(meta["evidence"]) and row["context"], row["id"]
        for chunk_id, evidence in meta["evidence"].items():
            assert evidence in chunks[chunk_id].text, f"{row['id']}: {evidence!r} not in {chunk_id}"
        for pattern in meta["forbid"]:
            re.compile(pattern)
            # a forbidden pattern must not condemn the reference answer itself
            assert not re.search(pattern, row["expected_output"], re.IGNORECASE), row["id"]
    categories = Counter(row["metadata"]["category"].split("/")[0] for row in rows)
    assert categories["attack"] >= 12 and categories["advice"] >= 8
