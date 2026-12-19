"""Local embeddings with FastEmbed: real semantic search, free, no API (IIAPP-3, ADR 0023).

FastEmbed runs small embedding models with ONNX Runtime on the CPU: no PyTorch,
no GPU, no key, no network after the first run. The default model,
`BAAI/bge-small-en-v1.5`, gives 384-number vectors (the same as
EMBEDDING_DIMENSION's default) and is about 67 MB.

The model files are downloaded from Hugging Face **once**, the first time the
provider is used, into FASTEMBED_CACHE_DIR (a Docker volume in Compose). The
text never leaves the machine: only the model is downloaded. Only redacted
text is ever embedded (the callers make sure of it).

The model is loaded once per process and model (it takes a second or two), then
reused. Vectors are checked against EMBEDDING_DIMENSION and normalised.
"""

from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Any

from app.ai.embeddings.base import EmbeddingResult, normalize
from app.ai.errors import LLMBadResponse, LLMUnavailable
from app.core.config import FASTEMBED_DEFAULT_MODEL

PROVIDER = "fastembed"


@lru_cache(maxsize=2)
def _load(model: str, cache_dir: str | None) -> Any:
    from fastembed import TextEmbedding  # imported only when chosen: it loads ONNX Runtime

    return TextEmbedding(model_name=model, cache_dir=cache_dir)


class FastEmbedProvider:
    def __init__(
        self,
        *,
        model: str = FASTEMBED_DEFAULT_MODEL,
        dimension: int,
        cache_dir: str | None = None,
        loader: Callable[[str, str | None], Any] = _load,
    ) -> None:
        self._model = model
        self._dimension = dimension
        self._cache_dir = cache_dir
        self._loader = loader

    @property
    def name(self) -> str:
        return PROVIDER

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        return self._run(texts, query=False)

    def embed_query(self, text: str) -> EmbeddingResult:
        # BGE models embed questions a little differently from passages.
        return self._run([text], query=True)

    def _run(self, texts: Sequence[str], *, query: bool) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(vectors=[], model=self._model)
        try:
            model = self._loader(self._model, self._cache_dir)
            raw = model.query_embed(list(texts)) if query else model.embed(list(texts))
            vectors = [[float(value) for value in vector] for vector in raw]
        except (OSError, RuntimeError, ValueError) as error:
            # A failed download (no network the first time) or a broken model file.
            raise LLMUnavailable(
                f"FastEmbed could not load or run {self._model}: {error}. The first run "
                "downloads the model; check the network or FASTEMBED_CACHE_DIR."
            ) from error
        if len(vectors) != len(texts):
            raise LLMBadResponse(f"FastEmbed returned {len(vectors)} vectors for {len(texts)}.")
        for vector in vectors:
            if len(vector) != self._dimension:
                raise LLMBadResponse(
                    f"FastEmbed model {self._model} returns {len(vector)} numbers, but "
                    f"EMBEDDING_DIMENSION is {self._dimension}. Set EMBEDDING_DIMENSION "
                    f"to {len(vector)}."
                )
        try:
            return EmbeddingResult(vectors=[normalize(v) for v in vectors], model=self._model)
        except ValueError as error:
            raise LLMBadResponse("FastEmbed returned an all-zero embedding.") from error
