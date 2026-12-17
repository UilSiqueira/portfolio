"""Run a pinned embedding model locally with ONNX Runtime (CPU).

Needs the optional `local-embeddings` group (`uv sync --group local-embeddings`) and the
weights from `make model`. Imports are lazy, so the rest of the package never needs them.
"""

from legal_chat.embeddings.models import EmbeddingModel

BATCH = 8
MAX_TOKENS = 1024  # the longest chunk is far below; caps memory on a bad input
Role = str  # "query" or "passage"


class LocalEmbedder:
    def __init__(self, model: EmbeddingModel) -> None:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        directory = model.directory
        onnx_file = directory / model.onnx_file
        if not onnx_file.exists():
            raise SystemExit(f"{model.key}: weights not found in {directory}; run `make model`")
        self.np = np
        self.model = model
        self.tokenizer = Tokenizer.from_file(str(directory / "onnx" / "tokenizer.json"))
        self.tokenizer.enable_truncation(min(MAX_TOKENS, model.max_tokens))
        pad = self.tokenizer.token_to_id("<pad>")  # XLM-RoBERTa family: <pad> is 1, not 0
        self.tokenizer.enable_padding(pad_id=pad or 0, pad_token="<pad>" if pad else "[PAD]")
        self.session = ort.InferenceSession(str(onnx_file), providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}
        outputs = [o.name for o in self.session.get_outputs()]
        # BGE-M3's export has "sentence_embedding" (the pooled [CLS]); else pool ourselves
        self.output = "sentence_embedding" if "sentence_embedding" in outputs else outputs[0]

    def embed(self, texts: list[str], role: Role = "passage") -> list[list[float]]:
        """L2-normalized dense vectors, pooled and prefixed as the model was trained."""
        np = self.np
        prefix = self.model.query_prefix if role == "query" else self.model.passage_prefix
        texts = [prefix + text for text in texts]
        vectors = []
        for start in range(0, len(texts), BATCH):
            encodings = self.tokenizer.encode_batch(texts[start : start + BATCH])
            feeds = {
                "input_ids": np.array([e.ids for e in encodings], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encodings], dtype=np.int64),
            }
            if "token_type_ids" in self.input_names:
                feeds["token_type_ids"] = np.zeros_like(feeds["input_ids"])
            output = self.session.run(
                [self.output], {k: v for k, v in feeds.items() if k in self.input_names}
            )[0]
            if output.ndim == 3 and self.model.pooling == "mean":
                mask = feeds["attention_mask"][:, :, None].astype(output.dtype)
                dense = (output * mask).sum(axis=1) / mask.sum(axis=1)
            elif output.ndim == 3:
                dense = output[:, 0]
            else:
                dense = output
            dense = dense / np.linalg.norm(dense, axis=1, keepdims=True)
            vectors.extend(dense.astype(np.float32).tolist())
        return vectors
