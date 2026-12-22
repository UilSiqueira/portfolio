"""Build the Lambda zip (`make package`): the app, its page and the agent's prompt.

No third-party packages: boto3 is in the Lambda Python runtime. The evals are left out.
Deterministic (entries sorted, fixed timestamps and modes), so the same inputs give the
same bytes and Terraform redeploys only when something changed.
"""

import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "lambda.zip"
PROMPT = "system-v2.md"  # OPS_AGENT_PROMPT in infra/ops-agent points at it
FIXED_TIME = (1980, 1, 1, 0, 0, 0)


def files() -> list[tuple[str, Path]]:
    src = ROOT / "src" / "ops_agent"
    entries = [
        (f"ops_agent/{p.relative_to(src).as_posix()}", p)
        for p in src.rglob("*")
        if p.is_file()
        and "__pycache__" not in p.parts
        and p.relative_to(src).parts[0] != "evals"
        and p.suffix in {".py", ".html", ".js", ".css", ".json", ".typed"}
    ]
    entries.append((f"ops_agent_data/prompts/{PROMPT}", ROOT / "prompts" / PROMPT))
    return sorted(entries)


def main() -> None:
    OUT.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name, path in files():
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, path.read_bytes())
    digest = hashlib.sha256(OUT.read_bytes()).hexdigest()[:16]
    print(f"{OUT.relative_to(ROOT)}: {len(files())} files, {OUT.stat().st_size} bytes, {digest}")


if __name__ == "__main__":
    main()
