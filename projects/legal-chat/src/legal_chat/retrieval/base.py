"""The interface every retriever variant implements, so the eval can compare them."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Hit:
    id: str
    score: float


class Retriever(Protocol):
    name: str

    def search(self, query: str, k: int = 10) -> list[Hit]:
        """The k best chunks for the query, best first."""
        ...
