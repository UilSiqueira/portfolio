"""Pinned embedding models. A model is identified by repository, revision and file hashes,
so a download is reproducible and a changed file fails loudly.

Weights live outside the repo, in `LEGAL_CHAT_MODELS_DIR` (default
`~/.cache/legal-chat/models`).
"""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelFile:
    path: str
    size: int
    sha256: str | None = None  # large files (Git LFS)
    git_blob: str | None = None  # small files: git blob id


@dataclass(frozen=True)
class EmbeddingModel:
    key: str
    repo: str
    revision: str
    license: str
    dimensions: int
    max_tokens: int
    files: tuple[ModelFile, ...]
    onnx_file: str = "onnx/model.onnx"
    pooling: str = "cls"  # "cls" (first token) or "mean" (average of the tokens)
    # Some models are trained with role prefixes (E5: "query: " and "passage: ").
    query_prefix: str = ""
    passage_prefix: str = ""

    @property
    def directory(self) -> Path:
        return models_dir() / self.repo.replace("/", "--") / self.revision

    def url(self, file: ModelFile) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{file.path}"


def models_dir() -> Path:
    default = Path.home() / ".cache" / "legal-chat" / "models"
    return Path(os.environ.get("LEGAL_CHAT_MODELS_DIR", default))


BGE_M3 = EmbeddingModel(
    key="bge-m3",
    repo="BAAI/bge-m3",
    revision="5617a9f61b028005a4858fdac845db406aefb181",
    license="MIT",
    dimensions=1024,
    max_tokens=8192,
    files=(
        ModelFile("onnx/model.onnx", 724923,
                  sha256="f84251230831afb359ab26d9fd37d5936d4d9bb5d1d5410e66442f630f24435b"),
        ModelFile("onnx/model.onnx_data", 2266820608,
                  sha256="1eebfb28493f67bba03ce0ef64bfdc7fc5a3bd9d7493f818bb1d78cd798416b4"),
        ModelFile("onnx/Constant_7_attr__value", 65552,
                  git_blob="3cdc05e5f550d8bd136f28efcea0ad5e6b4169c8"),
        ModelFile("onnx/tokenizer.json", 17082821,
                  sha256="6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790"),
        ModelFile("onnx/config.json", 698,
                  git_blob="aadef53b97586be7cafa2c06837a0bd53f1f1ded"),
    ),
)  # fmt: skip

_E5_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
_E5_COMMON = dict(
    repo="intfloat/multilingual-e5-small",
    revision=_E5_REVISION,
    license="MIT",
    dimensions=384,
    max_tokens=512,
    pooling="mean",
    query_prefix="query: ",
    passage_prefix="passage: ",
)
_E5_TOKENIZER = (
    ModelFile("onnx/tokenizer.json", 17082730,
              sha256="0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
    ModelFile("onnx/config.json", 653, git_blob="698e598c24523f3857295b11abec0703d19ea180"),
)  # fmt: skip

E5_SMALL = EmbeddingModel(
    key="e5-small",
    files=(
        ModelFile("onnx/model.onnx", 470268510,
                  sha256="ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665"),
        *_E5_TOKENIZER,
    ),
    **_E5_COMMON,
)  # fmt: skip

# int8-quantized export from the same revision: ~118 MB, small enough for a zip Lambda.
E5_SMALL_Q8 = EmbeddingModel(
    key="e5-small-q8",
    onnx_file="onnx/model_qint8_avx512_vnni.onnx",
    files=(
        ModelFile("onnx/model_qint8_avx512_vnni.onnx", 118346824,
                  sha256="dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88"),
        *_E5_TOKENIZER,
    ),
    **_E5_COMMON,
)  # fmt: skip

MODELS = {model.key: model for model in (BGE_M3, E5_SMALL, E5_SMALL_Q8)}
