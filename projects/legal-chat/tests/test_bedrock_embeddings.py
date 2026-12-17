"""Titan embedder with a fake Bedrock client: request shape and response parsing, offline."""

import io
import json

import pytest

from legal_chat.embeddings.bedrock import (
    COHERE_PROFILE_ID,
    TITAN_MODEL_ID,
    CohereEmbedder,
    TitanEmbedder,
)


class FakeClient:
    def __init__(self):
        self.calls = []

    def invoke_model(self, modelId, body, **kwargs):
        self.calls.append((modelId, json.loads(body)))
        payload = {"embedding": [0.6, 0.8], "inputTextTokenCount": 3}
        return {"body": io.BytesIO(json.dumps(payload).encode())}


def test_request_and_parsing():
    client = FakeClient()
    vectors = TitanEmbedder("titan-v2-512", client).embed(["a", "b"], role="query")
    assert vectors == [[0.6, 0.8], [0.6, 0.8]]
    assert client.calls[0] == (
        TITAN_MODEL_ID,
        {"inputText": "a", "dimensions": 512, "normalize": True},
    )


def test_counts_billed_tokens():
    embedder = TitanEmbedder("titan-v2-1024", FakeClient())
    embedder.embed(["a", "b", "c"])
    assert embedder.input_tokens == 9


def test_unknown_variant():
    with pytest.raises(SystemExit):
        TitanEmbedder("titan-v2-64", FakeClient())


class FakeCohere:
    def __init__(self):
        self.calls = []

    def invoke_model(self, modelId, body, **kwargs):
        request = json.loads(body)
        self.calls.append((modelId, request))
        payload = {"embeddings": {"float": [[0.1, 0.2] for _ in request["texts"]]}}
        return {
            "body": io.BytesIO(json.dumps(payload).encode()),
            "ResponseMetadata": {"HTTPHeaders": {"x-amzn-bedrock-input-token-count": "7"}},
        }


def test_cohere_batches_and_roles():
    client = FakeCohere()
    embedder = CohereEmbedder("cohere-v4-1024", client)
    vectors = embedder.embed([f"t{i}" for i in range(100)], role="query")
    assert len(vectors) == 100
    assert [len(request["texts"]) for _, request in client.calls] == [96, 4]
    model_id, request = client.calls[0]
    assert model_id == COHERE_PROFILE_ID
    assert request["input_type"] == "search_query"
    assert request["output_dimension"] == 1024
    assert embedder.input_tokens == 14


def test_cohere_passage_role():
    client = FakeCohere()
    CohereEmbedder("cohere-v4-1536", client).embed(["a"])
    assert client.calls[0][1]["input_type"] == "search_document"
