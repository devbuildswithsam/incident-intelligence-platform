"""Embedding providers behind one interface (ADR 0011, OPS-39).

    create_embedding_provider(settings)  ->  Mock, FastEmbed or OpenAICompatible provider

Which one is a setting (EMBEDDING_PROVIDER), so code never depends on a vendor.
`embedding_provider_for` rebuilds the embedder of a stored configuration
(provider, base URL, model, dimension), e.g. to embed a search query with the
configuration that made the index. The API key always comes from the settings.
"""

from app.ai.embeddings.base import EmbeddingProvider, EmbeddingResult, batched, normalize
from app.ai.embeddings.fastembed_provider import FastEmbedProvider
from app.ai.embeddings.mock import MockEmbeddingProvider
from app.ai.embeddings.openai_compatible import OpenAICompatibleEmbeddingProvider
from app.core.config import Settings


def embedding_provider_for(
    settings: Settings, *, provider: str, base_url: str | None, model: str, dimension: int
) -> EmbeddingProvider:
    """The embedder for one configuration. `provider` is "mock", "fastembed" or the
    API host."""
    if provider == "mock":
        return MockEmbeddingProvider(dimension=dimension, model=model)
    if provider == "fastembed":
        return FastEmbedProvider(
            model=model, dimension=dimension, cache_dir=settings.fastembed_cache_dir
        )
    if not base_url:
        raise ValueError(f"Embedding provider '{provider}' needs a base URL.")
    key = settings.embedding_api_key
    return OpenAICompatibleEmbeddingProvider(
        base_url=base_url,
        model=model,
        dimension=dimension,
        api_key=key.get_secret_value() if key else None,
        timeout_seconds=settings.embedding_timeout_seconds,
        max_retries=settings.embedding_max_retries,
    )


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """The embedder configured in settings (.env)."""
    identity = settings.embedding_identity
    return embedding_provider_for(
        settings,
        provider=str(identity["provider"]),
        base_url=settings.embedding_base_url,
        model=str(identity["model"]),
        dimension=settings.embedding_dimension,
    )


__all__ = [
    "EmbeddingProvider",
    "EmbeddingResult",
    "FastEmbedProvider",
    "MockEmbeddingProvider",
    "OpenAICompatibleEmbeddingProvider",
    "batched",
    "create_embedding_provider",
    "embedding_provider_for",
    "normalize",
]
