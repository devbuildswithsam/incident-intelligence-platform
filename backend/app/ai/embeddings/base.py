"""The embedding provider interface (ADR 0011, OPS-39).

An embedding turns a text into a list of numbers (a vector) that represents
its meaning: texts about the same thing get vectors pointing in a similar
direction. Every provider (the built-in mock, Ollama, a hosted API) offers
the same small interface, so the rest of the code never depends on a vendor.

Errors reuse the LLM provider's error classes (rate limited, unavailable,
rejected, bad response), so a failed call is recorded the same way.
"""

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]  # one per input text, same order, length 1 each
    model: str
    input_tokens: int | None = None
    attempts: int = 1  # 1 + the number of retries it took


class EmbeddingProvider(Protocol):
    @property
    def name(self) -> str:
        """Short label recorded in llm_calls, e.g. "mock" or "localhost"."""
        ...

    @property
    def model(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        """Embed one batch of texts. Raises LLMError (already retried if retryable)."""
        ...

    def embed_query(self, text: str) -> EmbeddingResult:
        """Embed one search question (OPS-40). Usually the same as `embed([text])`;
        the mock leaves out filler words first. Raises LLMError."""
        ...


def normalize(vector: Sequence[float]) -> list[float]:
    """Scale to length 1, so cosine similarity only compares directions."""
    length = math.sqrt(sum(value * value for value in vector))
    if length == 0:
        raise ValueError("Can't normalise a zero vector.")
    return [value / length for value in vector]


def batched[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    """Consecutive slices of at most `size` items."""
    if size < 1:
        raise ValueError("Batch size must be at least 1.")
    for start in range(0, len(items), size):
        yield items[start : start + size]
