"""Build the chunk file from the snapshot (`make ingest`). Offline and reproducible.

Fails when a snapshot file does not match its manifest hash, when a súmula cites a CDC
article that is not in the corpus, when a correction no longer finds the text it fixes,
or when a parse breaks an assumption (see parse.py).
"""

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

from legal_chat.corpus.fetch import DATA_DIR, MANIFEST
from legal_chat.corpus.parse import CorpusError, parse_norm, parse_sumula
from legal_chat.corpus.schema import LegalChunk
from legal_chat.corpus.sources import NORMS

# Typing errors in the source files, fixed after parsing: chunk id -> (exact text in the
# source, replacement). Found by comparing with the Planalto's compiled text
# (docs/evals/legal-chat-corpus-crosscheck.md, scripts/crosscheck_planalto.py). Each one
# must still find its text: when a refreshed source fixes it, the build fails and the
# entry is removed, so nothing is ever corrected twice.
CORRECTIONS: dict[str, tuple[str, str]] = {
    # The end of the sentence is repeated after the full stop.
    "cdc:art-90": (
        "suas disposições. civil, naquilo que não contrariar suas disposições.",
        "suas disposições.",
    ),
    # Doubled article.
    "cdc:art-115": ("de má-fé, a a associação autora", "de má-fé, a associação autora"),
}

BUILD_DIR = DATA_DIR.parent / "build"
CHUNKS_FILE = BUILD_DIR / "chunks.jsonl"
REPORT_FILE = BUILD_DIR / "ingest-report.json"


def load_snapshot() -> tuple[dict, dict[str, str]]:
    """Read the manifest and every file it lists, checking each SHA-256."""
    manifest = json.loads(MANIFEST.read_text())
    texts = {}
    for entry in manifest["files"]:
        data = (DATA_DIR / entry["local_path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise CorpusError(f"{entry['local_path']}: hash differs from the manifest")
        texts[entry["local_path"]] = data.decode("utf-8")
    return manifest, texts


def build_chunks() -> tuple[list[LegalChunk], dict]:
    manifest, texts = load_snapshot()
    snapshot = manifest["source"]["commit"]
    chunks: list[LegalChunk] = []
    report: dict = {"snapshot": snapshot, "fetched_at": manifest["fetched_at"], "norms": {}}

    for norm in NORMS:
        norm_chunks, norm_report = parse_norm(texts[f"laws/{norm.key}.md"], norm, snapshot)
        chunks.extend(norm_chunks)
        report["norms"][norm.key] = {
            "articles_seen": norm_report.articles_seen,
            "chunks": len(norm_chunks),
            "skipped_vetoed_or_revoked": norm_report.skipped,
        }

    article_ids = {chunk.id for chunk in chunks}
    sumulas = []
    for path, text in sorted(texts.items()):
        if path.startswith("laws/stj-sumulas/"):
            sumula = parse_sumula(text, snapshot)
            if sumula is None:
                raise CorpusError(f"{path}: in the snapshot but out of the niche")
            missing = [ref for ref in sumula.references if ref not in article_ids]
            if missing:
                raise CorpusError(f"{sumula.id}: cites articles not in the corpus: {missing}")
            sumulas.append(sumula)
    sumulas.sort(key=lambda chunk: int(chunk.id.rsplit("-", 1)[1]))
    chunks.extend(sumulas)
    report["stj_sumulas"] = {
        "scanned": manifest["stj_sumulas_scanned"],
        "chunks": len(sumulas),
        "linked_to_cdc_articles": sum(1 for s in sumulas if s.references),
    }
    chunks = correct(chunks)
    report["corrections"] = sorted(CORRECTIONS)
    report["total_chunks"] = len(chunks)
    return chunks, report


def correct(chunks: list[LegalChunk],
            corrections: dict[str, tuple[str, str]] = CORRECTIONS) -> list[LegalChunk]:  # fmt: skip
    """Apply `corrections`, each exactly once, to the chunk it names."""
    by_id = {chunk.id: chunk for chunk in chunks}
    for chunk_id, (wrong, right) in corrections.items():
        chunk = by_id.get(chunk_id)
        if chunk is None or chunk.text.count(wrong) != 1:
            raise CorpusError(f"{chunk_id}: correction no longer applies; remove it from build.py")
        by_id[chunk_id] = replace(chunk, text=chunk.text.replace(wrong, right))
    return [by_id[chunk.id] for chunk in chunks]


def main() -> int:
    try:
        chunks, report = build_chunks()
    except CorpusError as error:
        print(f"ingest failed: {error}", file=sys.stderr)
        return 1
    BUILD_DIR.mkdir(exist_ok=True)
    with CHUNKS_FILE.open("w") as out:
        for chunk in chunks:
            out.write(json.dumps(chunk.to_dict(), ensure_ascii=False) + "\n")
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    for key, info in report["norms"].items():
        print(
            f"  {key}: {info['chunks']} chunks ({len(info['skipped_vetoed_or_revoked'])} skipped)"
        )
    stj = report["stj_sumulas"]
    print(f"  stj: {stj['chunks']} súmulas, {stj['linked_to_cdc_articles']} linked to CDC articles")
    print(f"{report['total_chunks']} chunks -> {Path(CHUNKS_FILE).relative_to(DATA_DIR.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
