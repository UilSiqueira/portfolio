"""Embedding models on Amazon Bedrock: the managed alternatives to the local models.

Called through the IAM role (no key stored). Needs boto3 (the optional `bedrock` group
locally; the Lambda runtime ships it) and AWS credentials for the portfolio account.

- Titan Text Embeddings v2 (Amazon): no query/passage roles, one text per call.
  US$ 0.00002 per 1K input tokens (AWS Price List API, us-east-2, 2026-12-09).
- Cohere Embed v4: multilingual, query/passage roles (`input_type`), up to 96 texts per
  call; in us-east-2 only through the cross-Region inference profile. Sold through AWS
  Marketplace: US$ 0.12 per 1M input tokens (AWS Price List API, us-east-2, 2026-12-10).

The whole eval set (chunks, golden questions and gate anchors) is well under 0.1M tokens.
"""

import json

REGION = "us-east-2"
TITAN_MODEL_ID = "amazon.titan-embed-text-v2:0"
COHERE_PROFILE_ID = "us.cohere.embed-v4:0"
# Cache key -> output dimensions. Titan v2: 256, 512, 1024. Cohere v4: 256 to 1536.
TITAN_MODELS = {"titan-v2-1024": 1024, "titan-v2-512": 512}
COHERE_MODELS = {"cohere-v4-1536": 1536, "cohere-v4-1024": 1024}
BEDROCK_MODELS = {**TITAN_MODELS, **COHERE_MODELS}
COHERE_BATCH = 96
COHERE_ROLES = {"passage": "search_document", "query": "search_query"}


def _client():
    import boto3
    from botocore.config import Config

    config = Config(retries={"mode": "adaptive", "max_attempts": 8})
    return boto3.client("bedrock-runtime", region_name=REGION, config=config)


def _billed_tokens(response: dict) -> int:
    headers = response.get("ResponseMetadata", {}).get("HTTPHeaders", {})
    return int(headers.get("x-amzn-bedrock-input-token-count", 0))


class TitanEmbedder:
    def __init__(self, key: str, client=None) -> None:
        if key not in TITAN_MODELS:
            raise SystemExit(f"unknown Titan variant {key!r}; one of {sorted(TITAN_MODELS)}")
        self.dimensions = TITAN_MODELS[key]
        self.client = client or _client()
        self.input_tokens = 0

    def embed(self, texts: list[str], role: str = "passage") -> list[list[float]]:
        """L2-normalized vectors (Titan's `normalize`); `role` is ignored."""
        vectors = []
        for text in texts:
            body = {"inputText": text, "dimensions": self.dimensions, "normalize": True}
            response = self.client.invoke_model(modelId=TITAN_MODEL_ID, body=json.dumps(body))
            payload = json.loads(response["body"].read())
            self.input_tokens += payload.get("inputTextTokenCount", 0)
            vectors.append(payload["embedding"])
        return vectors


class CohereEmbedder:
    def __init__(self, key: str, client=None) -> None:
        if key not in COHERE_MODELS:
            raise SystemExit(f"unknown Cohere variant {key!r}; one of {sorted(COHERE_MODELS)}")
        self.dimensions = COHERE_MODELS[key]
        self.client = client or _client()
        self.input_tokens = 0

    def embed(self, texts: list[str], role: str = "passage") -> list[list[float]]:
        """Float vectors, in batches of 96. `truncate: NONE`: an over-long text fails
        loudly instead of being embedded in part."""
        vectors = []
        for start in range(0, len(texts), COHERE_BATCH):
            body = {
                "texts": texts[start : start + COHERE_BATCH],
                "input_type": COHERE_ROLES[role],
                "embedding_types": ["float"],
                "output_dimension": self.dimensions,
                "truncate": "NONE",
            }
            response = self.client.invoke_model(modelId=COHERE_PROFILE_ID, body=json.dumps(body))
            payload = json.loads(response["body"].read())
            self.input_tokens += _billed_tokens(response)
            vectors += payload["embeddings"]["float"]
        return vectors


def make_bedrock_embedder(key: str, client=None):
    if key in COHERE_MODELS:
        return CohereEmbedder(key, client)
    return TitanEmbedder(key, client)
