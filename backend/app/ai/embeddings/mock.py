"""The mock embedder: a deterministic "hashing" embedder. No download, no network.

It's the default (EMBEDDING_PROVIDER=mock), so the app, the tests and CI
work offline. How it works (ADR 0011):

1. Lowercase the text and split it into words (letters and digits).
2. Hash each word, and each pair of neighbouring words, to one of
   `dimension` slots, adding +1 or -1 (the sign also comes from the hash).
3. Scale the vector to length 1.

Texts that share words get similar vectors. It doesn't understand meaning
("restart" and "reboot" are unrelated to it), but it gives the same vectors
on every machine and every run, so tests can check exact results.

A search question is embedded **without its filler words** ("how", "do",
"the": see keywords.py). Those words are in every chunk, so with them every
chunk looked a little similar to every question, even an off-topic one.
Only the question changes: the stored chunk vectors stay exactly the same,
so this doesn't change the embedding configuration (OPS-40).
"""

import hashlib
import re
from collections.abc import Sequence

from app.ai.embeddings.base import EmbeddingResult, normalize
from app.ai.embeddings.keywords import content_words

WORD = re.compile(r"[a-z0-9]+")


class MockEmbeddingProvider:
    def __init__(self, dimension: int, model: str = "mock-hash") -> None:
        if dimension < 1:
            raise ValueError("The dimension must be at least 1.")
        self._dimension = dimension
        self._model = model
        self.calls = 0  # how many batches were embedded (handy in tests)

    @property
    def name(self) -> str:
        return "mock"

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        self.calls += 1
        return EmbeddingResult(vectors=[self.vector(text) for text in texts], model=self._model)

    def embed_query(self, text: str) -> EmbeddingResult:
        self.calls += 1
        return EmbeddingResult(vectors=[self.query_vector(text)], model=self._model)

    def query_vector(self, text: str) -> list[float]:
        """The vector of a search question: its content words only."""
        return self.vector(" ".join(content_words(text)))

    def vector(self, text: str) -> list[float]:
        words = WORD.findall(text.lower())
        features = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
        vector = [0.0] * self._dimension
        for feature in features:
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            number = int.from_bytes(digest, "big")
            slot = number % self._dimension
            vector[slot] += 1.0 if (number >> 63) & 1 else -1.0
        if not any(vector):
            # No words (or they cancelled out): a fixed unit vector, never zeros,
            # because cosine similarity with a zero vector is undefined.
            vector[0] = 1.0
        return normalize(vector)
