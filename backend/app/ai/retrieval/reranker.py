"""Re-ranking: a second, closer look at the best candidates (IIAPP-4, ADR 0024).

A search compares a question with every passage through vectors made
**separately** (fast, but rough). A cross-encoder reads the question and one
passage **together** and scores how well that passage answers it: slower, so
it only re-orders the first candidates (RETRIEVAL_CANDIDATES), but more
precise.

`fastembed` runs `Xenova/ms-marco-MiniLM-L-6-v2` (about 80 MB, Apache-2.0)
with ONNX Runtime on the CPU: free, no key, downloaded once into
FASTEMBED_CACHE_DIR. Only redacted text is given to it (the question is
redacted by the search, the passages are stored redacted). Off by default
(RERANKER=none), so the default setup needs no download.
"""

from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Any, Protocol

from app.ai.errors import LLMUnavailable
from app.core.config import Settings


class Reranker(Protocol):
    @property
    def name(self) -> str: ...

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        """One relevance score per passage (higher = better). Raises LLMUnavailable."""
        ...


@lru_cache(maxsize=2)
def _load(model: str, cache_dir: str | None) -> Any:
    from fastembed.rerank.cross_encoder import TextCrossEncoder  # only when chosen

    return TextCrossEncoder(model_name=model, cache_dir=cache_dir)


class FastEmbedReranker:
    def __init__(
        self,
        model: str,
        cache_dir: str | None = None,
        loader: Callable[[str, str | None], Any] = _load,
    ) -> None:
        self.model = model
        self._cache_dir = cache_dir
        self._loader = loader

    @property
    def name(self) -> str:
        return f"fastembed/{self.model}"

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        try:
            model = self._loader(self.model, self._cache_dir)
            values = [float(score) for score in model.rerank(query, list(passages))]
        except (OSError, RuntimeError, ValueError) as error:
            raise LLMUnavailable(
                f"The re-ranker {self.model} could not run: {error}. The first run "
                "downloads the model; check the network or FASTEMBED_CACHE_DIR."
            ) from error
        if len(values) != len(passages):
            raise LLMUnavailable(
                f"The re-ranker returned {len(values)} scores for {len(passages)}."
            )
        return values


def build_reranker(settings: Settings) -> Reranker | None:
    """The re-ranker chosen in settings (RERANKER), or None."""
    if settings.reranker == "fastembed":
        return FastEmbedReranker(settings.reranker_model, settings.fastembed_cache_dir)
    return None
