"""Vectors cached by content hash, committed under `evals/vectors/`.

The eval in CI reads vectors from here instead of running a 2 GB model or calling a paid
API. `make embed` fills in whatever is missing; a changed chunk or question gets a new
hash, so a stale vector is never used. Stored as float16 (plenty for cosine ranking).
"""

import base64
import hashlib
import json
import struct
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[3]
VECTORS_DIR = PROJECT_DIR / "evals" / "vectors"


def text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def _encode(vector: list[float]) -> str:
    return base64.b64encode(struct.pack(f"<{len(vector)}e", *vector)).decode("ascii")


def _decode(data: str) -> list[float]:
    raw = base64.b64decode(data)
    return list(struct.unpack(f"<{len(raw) // 2}e", raw))


class VectorCache:
    def __init__(self, model_key: str, directory: Path = VECTORS_DIR) -> None:
        self.path = directory / f"{model_key}.jsonl"
        self.vectors: dict[str, list[float]] = {}
        if self.path.exists():
            with self.path.open(encoding="utf-8") as lines:
                for line in lines:
                    row = json.loads(line)
                    self.vectors[row["hash"]] = _decode(row["v"])

    def get(self, text: str) -> list[float] | None:
        return self.vectors.get(text_key(text))

    def raw(self, text: str) -> str:
        """The stored (encoded) form of a cached vector, to copy it unchanged."""
        return _encode(self.vectors[text_key(text)])

    def missing(self, texts: list[str]) -> list[str]:
        return [text for text in dict.fromkeys(texts) if text_key(text) not in self.vectors]

    def save(self, texts: list[str], vectors: list[list[float]], keep: list[str]) -> None:
        """Add new vectors and drop any whose text is no longer in `keep`."""
        for text, vector in zip(texts, vectors, strict=True):
            self.vectors[text_key(text)] = vector
        wanted = {text_key(text) for text in keep}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as out:
            for key in sorted(wanted & self.vectors.keys()):
                out.write(json.dumps({"hash": key, "v": _encode(self.vectors[key])}) + "\n")
