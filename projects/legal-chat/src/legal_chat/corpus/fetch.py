"""Download the legal texts into the versioned snapshot (`data/laws/` + `data/manifest.json`).

Run it only to refresh the snapshot (`make fetch`). Everything else reads the snapshot, so
builds are reproducible and need no network.
"""

import hashlib
import json
import shutil
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from legal_chat.corpus.parse import parse_sumula
from legal_chat.corpus.sources import (
    COMMIT,
    NORMS,
    REPO,
    STJ_SUMULA_COUNT,
    STJ_SUMULAS_DIR,
    raw_url,
)

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
LAWS_DIR = DATA_DIR / "laws"
MANIFEST = DATA_DIR / "manifest.json"
USER_AGENT = "legal-chat-corpus-fetch/0.1"


def download(path: str, attempts: int = 3) -> bytes:
    request = urllib.request.Request(raw_url(path), headers={"User-Agent": USER_AGENT})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except OSError:
            if attempt == attempts:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect() -> dict[str, bytes]:
    """Download everything and pick the files to keep, without touching the disk."""
    selected: dict[str, bytes] = {}
    for norm in NORMS:
        selected[norm.path] = download(norm.path)
        print(f"  {norm.key}: {len(selected[norm.path]):,} bytes")

    sumula_paths = [f"{STJ_SUMULAS_DIR}/sumula-{n}.md" for n in range(1, STJ_SUMULA_COUNT + 1)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        contents = list(pool.map(download, sumula_paths))
    kept = 0
    for path, data in zip(sumula_paths, contents, strict=True):
        if parse_sumula(data.decode("utf-8"), COMMIT) is not None:
            selected[path] = data
            kept += 1
    print(f"  stj súmulas: {kept} of {len(sumula_paths)} kept (consumer law, in force)")
    return selected


def local_path(source_path: str) -> Path:
    """Where a source file lives in the snapshot, relative to DATA_DIR."""
    for norm in NORMS:
        if norm.path == source_path:
            return Path("laws") / f"{norm.key}.md"
    return Path("laws") / "stj-sumulas" / Path(source_path).name


def main() -> int:
    selected = collect()  # fails before writing anything if a download or a parse fails

    # Write a complete new snapshot next to the old one, then swap them.
    staging = DATA_DIR / "laws.new"
    shutil.rmtree(staging, ignore_errors=True)
    files = []
    for source_path, data in selected.items():
        relative = local_path(source_path)
        target = staging / relative.relative_to("laws")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        files.append(
            {"source_path": source_path, "local_path": str(relative), "sha256": sha256(data)}
        )
    old = DATA_DIR / "laws.old"
    shutil.rmtree(old, ignore_errors=True)
    if LAWS_DIR.exists():
        LAWS_DIR.rename(old)
    staging.rename(LAWS_DIR)
    shutil.rmtree(old, ignore_errors=True)

    manifest = {
        "source": {
            "repository": f"https://github.com/{REPO}",
            "commit": COMMIT,
            "license": "texts in the public domain (Lei 9.610/1998, art. 8)",
        },
        "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stj_sumulas_scanned": STJ_SUMULA_COUNT,
        "files": files,
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(f"manifest: {len(files)} files, commit {COMMIT[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
