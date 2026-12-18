"""Content words: the words of a text that say what it is about (OPS-40).

    content_words("How do I renew the TLS certificate?")  ->  ["renew", "tls", "certificate"]

Three users:

- The mock embedder embeds a **search question** without its filler words
  ("how", "do", "the", ...). Those words appear in every document, so they
  made every chunk look a little similar to every question.
- The keyword check of a knowledge search (RAG_MIN_KEYWORD_COVERAGE): what
  share of the question's content words a chunk contains.
- Incident profiles (OPS-41) are embedded as `keyword_text`: without filler
  words, so two incidents don't look alike just because both say "the" and
  "was".

The list is short and English only. It's a helper for the keyword-level mock,
not a language model.
"""

import re
from collections.abc import Iterable

WORD = re.compile(r"[a-z0-9]+")

_FILLER_WORDS = """
    a about above after again against all also am an and any are as at be because been
    before being below between both but by can could did do does doing done down during
    each explain few for from further get gets getting go goes going got had has have
    having he her here hers him his how i if in into is it its just know let like make
    me might more most must my need needs no nor not now of off on once only or other
    our out over own please same shall she should show so some such tell than that the
    their them then there these they this those through to too under until up us very
    want was we were what when where whether which while who whom whose why will with
    would you your
"""
STOPWORDS = frozenset(_FILLER_WORDS.split())


def content_words(text: str) -> list[str]:
    """Lowercase words without filler words or single letters, in order, without repeats."""
    words = (word for word in WORD.findall(text.lower()) if len(word) > 1)
    return list(dict.fromkeys(word for word in words if word not in STOPWORDS))


def keyword_text(text: str) -> str:
    """The text's words without filler words or single letters, lowercase, in order,
    repeats kept: "The pool was exhausted" -> "pool exhausted" (OPS-41)."""
    words = WORD.findall(text.lower())
    return " ".join(word for word in words if len(word) > 1 and word not in STOPWORDS)


def keyword_coverage(question_words: Iterable[str], texts: Iterable[str]) -> float:
    """The share (0 to 1) of the question's content words that appear in the texts.

    A question without content words ("how do I?") covers nothing: 0.
    """
    wanted = set(question_words)
    if not wanted:
        return 0.0
    found: set[str] = set()
    for text in texts:
        found.update(WORD.findall(text.lower()))
    return len(wanted & found) / len(wanted)
