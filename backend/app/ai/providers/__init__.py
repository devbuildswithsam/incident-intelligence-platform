"""LLM providers behind one interface (ADR 0008).

    create_provider(settings)  ->  MockProvider | OpenAICompatibleProvider

Which one is a setting (LLM_PROVIDER), so code never depends on a vendor.
"""

from app.ai.providers.base import (
    LLMBadResponse,
    LLMError,
    LLMProvider,
    LLMRateLimited,
    LLMRejected,
    LLMResponse,
    LLMUnavailable,
    Message,
    StructuredRequest,
)
from app.ai.providers.mock import MockProvider
from app.ai.providers.openai_compatible import OpenAICompatibleProvider
from app.core.config import Settings


def create_provider(settings: Settings) -> LLMProvider:
    """The provider configured in settings (.env)."""
    if settings.llm_provider == "mock":
        return MockProvider()
    # The settings check already required these for openai_compatible.
    assert settings.llm_base_url and settings.llm_model
    return OpenAICompatibleProvider(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
        json_mode=settings.llm_json_mode,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
    )


__all__ = [
    "LLMBadResponse",
    "LLMError",
    "LLMProvider",
    "LLMRateLimited",
    "LLMRejected",
    "LLMResponse",
    "LLMUnavailable",
    "Message",
    "MockProvider",
    "OpenAICompatibleProvider",
    "StructuredRequest",
    "create_provider",
]
