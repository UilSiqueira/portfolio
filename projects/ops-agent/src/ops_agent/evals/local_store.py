"""An in-process DynamoDB (moto) with the store's table, for tests and offline evals."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

TABLE = "ops-agent-local"


@contextmanager
def local_dynamodb(table: str = TABLE) -> Iterator[Any]:
    """Yields a boto3 DynamoDB client backed by moto; nothing leaves the process."""
    import boto3
    from moto import mock_aws  # dev dependency: never imported by the Lambda

    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-2")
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
