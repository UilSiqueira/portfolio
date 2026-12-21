"""An in-process DynamoDB (moto) with the store's table, for tests and offline evals."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

TABLE = "ops-agent-local"
# moto intercepts every AWS call and swaps the credentials in the environment for fake ones.
# A real model in the eval needs both left alone (2026-12-21: "security token invalid"):
# - Bedrock's URLs pass through, so only DynamoDB is simulated;
# - the environment is untouched: `aws login` credentials are re-read from it when they
#   are refreshed, at signing time. The simulated table's client gets fake keys instead.
CONFIG = {
    "core": {
        "mock_credentials": False,
        "passthrough": {"urls": [r"https://bedrock-runtime\.[a-z0-9-]+\.amazonaws\.com/.*"]},
    }
}


@contextmanager
def local_dynamodb(table: str = TABLE) -> Iterator[Any]:
    """Yields a boto3 DynamoDB client backed by moto; only Bedrock calls leave the process."""
    import boto3
    from moto import mock_aws  # dev dependency: never imported by the Lambda

    with mock_aws(config=CONFIG):
        client = boto3.client(
            "dynamodb",
            region_name="us-east-2",
            aws_access_key_id="testing",  # moto's table: never sent to AWS
            aws_secret_access_key="testing",
        )
        client.create_table(
            TableName=table,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield client
