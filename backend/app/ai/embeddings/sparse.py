"""Sparse (keyword) vectors for Qdrant: BM25 term weights, built in (IIAPP-3, ADR 0020).

A dense vector captures meaning; a sparse vector captures **exact words**: error
codes, service names, config keys such as `max_pool_size`. Hybrid search
(IIAPP-4) combines both.

A sparse vector lists only the words a text contains: `indices` are the words
(hashed to numbers), `values` their weights. The weights follow BM25, the
classic search-engine formula, split in two:

- here, the **term frequency** part: a word used more often counts more, but
  with diminishing returns (`k1`), and long chunks don't win just by being long
  (`b`, against an average length);
- in Qdrant, the **inverse document frequency** part (rare words count more),
  computed from the whole collection: the collection's sparse vector is
  created with `modifier=IDF`.

Built in rather than FastEmbed's `Qdrant/bm25` model: that one downloads its
word lists on first use, and this must work offline and give the same vectors
in tests, CI and production. Only redacted text is ever encoded.
"""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass

# BM25's usual constants (the same as FastEmbed's BM25).
K1 = 1.2
B = 0.75
AVERAGE_LENGTH = 256  # words in a typical chunk; only the ratio matters

# Words that carry no meaning for search. Short on purpose: error messages are
# full of short words that do matter ("not", "no", "off" stay).
STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
    ]
)
# Letters, digits and the joiners inside identifiers: "max_pool_size",
# "payment-gateway", "v2.4", "EV-LOG-1" stay one word each.
WORD = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")


@dataclass(frozen=True)
class SparseVector:
    indices: list[int]
    values: list[float]


def words(text: str) -> list[str]:
    """The text's searchable words: lower case, without stop words."""
    return [word for word in WORD.findall(text.lower()) if word not in STOP_WORDS]


def word_id(word: str) -> int:
    """A stable number for a word (32 bits; the same in every process and version)."""
    return int.from_bytes(hashlib.blake2b(word.encode("utf-8"), digest_size=4).digest(), "big")


def encode_document(text: str) -> SparseVector:
    """BM25 term-frequency weights for a stored chunk."""
    counts = Counter(words(text))
    length = sum(counts.values())
    norm = K1 * (1 - B + B * length / AVERAGE_LENGTH)
    weights = {word_id(word): tf * (K1 + 1) / (tf + norm) for word, tf in counts.items()}
    return _vector(weights)


def encode_query(text: str) -> SparseVector:
    """A search question: each word once, weight 1 (Qdrant adds the IDF part)."""
    return _vector({word_id(word): 1.0 for word in set(words(text))})


def _vector(weights: dict[int, float]) -> SparseVector:
    indices = sorted(weights)  # two words with the same hash share one weight
    return SparseVector(indices=indices, values=[weights[i] for i in indices])
