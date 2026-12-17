"""Download a pinned embedding model and check every file (`make model`).

python -m legal_chat.embeddings.download bge-m3
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

from legal_chat.embeddings.models import MODELS, EmbeddingModel, ModelFile

CHUNK = 1 << 20


def _digest(path: Path, file: ModelFile) -> bool:
    if file.sha256:
        digest = hashlib.sha256()
    else:  # git blob id: sha1 of "blob <size>\0" + content
        digest = hashlib.sha1(f"blob {file.size}\0".encode(), usedforsecurity=False)
    with path.open("rb") as data:
        while block := data.read(CHUNK):
            digest.update(block)
    return digest.hexdigest() == (file.sha256 or file.git_blob)


def fetch(model: EmbeddingModel) -> Path:
    for file in model.files:
        target = model.directory / file.path
        if target.exists() and target.stat().st_size == file.size and _digest(target, file):
            print(f"ok      {file.path}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        request = urllib.request.Request(
            model.url(file), headers={"User-Agent": "legal-chat-model-fetch/0.1"}
        )
        print(f"get     {file.path} ({file.size / 1e6:.1f} MB)", flush=True)
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
            while block := response.read(CHUNK):
                out.write(block)
        if partial.stat().st_size != file.size or not _digest(partial, file):
            partial.unlink()
            raise SystemExit(f"{file.path}: size or hash differs from the pinned value")
        partial.rename(target)
    print(f"{model.key} -> {model.directory}")
    return model.directory


def main(argv: list[str]) -> int:
    keys = argv or list(MODELS)
    for key in keys:
        fetch(MODELS[key])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
