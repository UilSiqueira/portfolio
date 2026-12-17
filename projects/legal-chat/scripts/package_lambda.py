"""Build the Lambda zip (`make package`): runtime dependencies, the app and its data.

Deterministic: entries sorted, fixed timestamps and modes, so the same inputs give the same
bytes and Terraform redeploys only when something really changed. Dependencies are the
locked runtime ones (`uv export`), installed for Linux arm64 / Python 3.13 as wheels only,
minus boto3 and botocore with their dependencies: the Lambda runtime ships them, and the
Anthropic SDK needs only botocore >= 1.31.57 for SigV4 (ADR-0017).
The evals and the local-model modules are left out; the Bedrock embedder and the vector
cache go in, with the vectors of the chunks and gate anchors for the deployed model.
"""

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGE = BUILD / "lambda"
OUT = BUILD / "lambda.zip"
WRAPPER = "stream-runtime"  # executable: Lambda runs it (AWS_LAMBDA_EXEC_WRAPPER)
DATA = "legal_chat_data"  # LEGAL_CHAT_DATA_DIR / LEGAL_CHAT_PROMPTS_DIR point here
SKIP_MODULES = {"evals"}
# Local ONNX models and the embedding CLI: eval-time only, they need the local-embeddings group.
SKIP_FILES = {"embeddings": {"local.py", "download.py", "embed.py", "models.py"}}
EMBEDDINGS = "cohere-v4-1024"  # must match LEGAL_CHAT_EMBEDDINGS in infra/legal-chat
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
# In the Lambda Python runtime already; packaging them would add ~35 MB for nothing.
RUNTIME_PROVIDED = {"boto3", "botocore", "s3transfer", "jmespath", "python-dateutil", "six",
                    "urllib3"}  # fmt: skip


def run(*args: str) -> str:
    return subprocess.run(args, cwd=ROOT, check=True, capture_output=True, text=True).stdout


def stage() -> None:
    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True)
    requirements = BUILD / "lambda-requirements.txt"
    locked = (
        run(
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-project",
            "--no-hashes",
            "--format",
            "requirements-txt",
        )  # fmt: skip
    ).splitlines()
    requirements.write_text(
        "\n".join(
            line for line in locked
            if line.split("==")[0].split("[")[0].strip().lower() not in RUNTIME_PROVIDED
        ) + "\n"
    )  # fmt: skip
    run("uv", "pip", "install", "--quiet", "--target", str(STAGE), "-r", str(requirements),
        "--python-platform", "aarch64-manylinux2014", "--python-version", "3.13",
        "--only-binary", ":all:")  # fmt: skip
    shutil.copytree(
        ROOT / "src" / "legal_chat",
        STAGE / "legal_chat",
        ignore=lambda d, names: [
            n for n in names
            if n == "__pycache__"
            or (Path(d).name == "legal_chat" and n in SKIP_MODULES)
            or n in SKIP_FILES.get(Path(d).name, ())
        ],
    )  # fmt: skip
    data = STAGE / DATA
    (data / "prompts").mkdir(parents=True)
    for name in ("chunks.jsonl", "ingest-report.json"):
        shutil.copy2(BUILD / name, data / name)
    for prompt in sorted((ROOT / "prompts").glob("*.md")):
        shutil.copy2(prompt, data / "prompts" / prompt.name)
    export_vectors(data / f"{EMBEDDINGS}.jsonl")
    # The streaming runtime's entry (ADR-0020), at the root: /var/task/stream-runtime.
    shutil.copy2(ROOT / "lambda" / WRAPPER, STAGE / WRAPPER)


def export_vectors(out: Path) -> None:
    """The deployed model's vectors for the chunks, their parts and the gate anchors only
    (not the golden questions). Fails if any is missing: a stale cache must not ship (run
    `make embed`)."""
    from legal_chat.corpus.build import build_chunks
    from legal_chat.embeddings.cache import VectorCache, text_key
    from legal_chat.guardrails.scope import anchor_texts

    cache = VectorCache(EMBEDDINGS)
    chunks, _ = build_chunks()
    texts = [chunk.context_text for chunk in chunks] + anchor_texts()
    texts += [part for chunk in chunks for part in chunk.parts]
    missing = [text for text in texts if cache.get(text) is None]
    if missing:
        sys.exit(f"{len(missing)} texts have no {EMBEDDINGS} vector; run make embed-bedrock")
    lines = sorted({text_key(t): cache.raw(t) for t in texts}.items())
    out.write_text("".join(json.dumps({"hash": k, "v": v}) + "\n" for k, v in lines))


def write_zip() -> None:
    files = sorted(
        p for p in STAGE.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.name != ".lock"
    )  # fmt: skip
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(STAGE).as_posix(), FIXED_TIME)
            info.external_attr = (0o755 if path.name == WRAPPER else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes(), compresslevel=9)


def main() -> None:
    if not (BUILD / "chunks.jsonl").exists():
        sys.exit("build/chunks.jsonl is missing; run `make ingest` first")
    stage()
    write_zip()
    digest = hashlib.sha256(OUT.read_bytes()).hexdigest()
    print(f"{OUT.relative_to(ROOT)}: {OUT.stat().st_size / 1024:.0f} KiB, sha256 {digest[:16]}…")


if __name__ == "__main__":
    main()
