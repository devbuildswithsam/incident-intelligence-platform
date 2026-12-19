"""Chat models through LangChain: one client for every provider (ADR 0019).

    build_llm(settings)  ->  ChatLlm   (mock, Groq, Gemini or Ollama, from LLM_PROVIDER)

`ChatLlm.generate_structured` asks the model for an answer that follows a Pydantic
schema, using LangChain's `with_structured_output` (the provider gets the schema as a
tool or JSON schema). It returns the raw answer text: the caller validates it with the
same schema and can ask once more with the problems listed (the repair step).

Around the model call:
- provider errors (SDK exceptions) become `app.ai.errors` kinds (rate limited,
  unavailable, rejected), so callers don't depend on any vendor;
- a provider refusing the model's *answer* because it broke the schema (Groq's
  "tool_use_failed") gives that answer back as text, so the caller's repair step
  handles it like any invalid answer (IIAPP-12);
- rate limits, timeouts and server errors are retried with exponential backoff
  (LangChain's `with_retry`); the SDKs' own retries are off, so attempts are counted;
- with LLM_FALLBACK_PROVIDER set, a second model answers when the first one fails
  (LangChain's `with_fallbacks`), e.g. Ollama when Groq's free tier says 429.

No prompt or answer text is logged here.
"""

import json
from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable, RunnableConfig, RunnableLambda

from app.ai.errors import LLMBadResponse, LLMError, LLMRateLimited, LLMRejected, LLMUnavailable
from app.ai.llm.mock import MOCK_MODEL, MockChatModel, Responder, mock_rca_answer
from app.ai.llm.request import LLMResponse, StructuredRequest
from app.core.config import Settings

MAX_ERROR_MESSAGE = 300
MAX_BACKOFF_SECONDS = 30.0

# How each provider is asked for structured output by default (LLM_STRUCTURED_OUTPUT
# overrides it): Groq's models reliably support tool calling; Gemini and Ollama
# enforce a JSON schema natively.
DEFAULT_METHOD = {"groq": "function_calling", "gemini": "json_schema", "ollama": "json_schema"}


class ChatLlm:
    """One configured chat model (and its optional fallback), with retries."""

    def __init__(
        self,
        chat_model: BaseChatModel,
        *,
        provider: str,
        model: str,
        method: str = "json_schema",
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
        fallback: "ChatLlm | None" = None,
    ) -> None:
        self.chat_model = chat_model
        self.provider = provider
        self.model = model
        self.method = method
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds  # first wait; doubles each retry (0 in tests)
        self.fallback = fallback

    @property
    def name(self) -> str:
        """Short label recorded in llm_calls, e.g. "mock" or "groq"."""
        return self.provider

    def generate_structured(
        self, request: StructuredRequest, config: RunnableConfig | None = None
    ) -> LLMResponse:
        """The model's answer as text. Raises an LLMError after retries and fallback."""
        attempts = [0]
        chain: Runnable = self._with_retry(request, attempts)
        if self.fallback is not None:
            chain = chain.with_fallbacks(
                [self.fallback._with_retry(request, attempts)], exceptions_to_handle=(LLMError,)
            )
        config = {**(config or {}), "run_name": request.name}
        try:
            return chain.invoke(request.messages, config=config)
        except LLMError as error:
            error.attempts = attempts[0]
            raise

    def _with_retry(self, request: StructuredRequest, attempts: list[int]) -> Runnable:
        structured = self.chat_model.with_structured_output(
            request.schema, method=self.method, include_raw=True
        )

        def call(messages: Any, config: RunnableConfig) -> LLMResponse:
            attempts[0] += 1
            try:
                result = structured.invoke(messages, config=config)
            except Exception as error:  # SDKs raise their own types: map them
                if is_schema_mismatch(error):
                    return self._mismatched_answer(error, attempts[0])
                raise to_llm_error(error, self.provider) from error
            return self._response(result["raw"], attempts[0])

        runnable = RunnableLambda(call, name=f"{self.provider}:{self.model}")
        if self.max_retries == 0:
            return runnable
        return runnable.with_retry(
            retry_if_exception_type=(LLMRateLimited, LLMUnavailable),
            stop_after_attempt=self.max_retries + 1,
            wait_exponential_jitter=True,
            exponential_jitter_params={
                "initial": self.backoff_seconds,
                "max": MAX_BACKOFF_SECONDS,
                "jitter": self.backoff_seconds,
            },
        )

    def _mismatched_answer(self, error: Exception, attempts: int) -> LLMResponse:
        """The model's answer from a "didn't match the schema" error, as a normal answer.

        The caller validates it like any answer, finds the problems and asks once
        more (the repair step). Without the answer there is nothing to repair: a
        bad response, not a refused request.
        """
        text = failed_generation(error)
        if not text:
            raise LLMBadResponse(
                f"{self.provider}'s answer did not match the schema and was not returned."
            ) from error
        return LLMResponse(text=text, provider=self.provider, model=self.model, attempts=attempts)

    def _response(self, raw: AIMessage, attempts: int) -> LLMResponse:
        if not isinstance(raw, AIMessage):
            raise LLMBadResponse(f"{self.provider} gave no message.")
        usage = raw.usage_metadata or {}
        model = raw.response_metadata.get("model_name") or raw.response_metadata.get("model")
        return LLMResponse(
            text=answer_text(raw),
            provider=self.provider,
            model=str(model or self.model),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            attempts=attempts,
        )


def answer_text(raw: AIMessage) -> str:
    """The answer as text: a tool call's arguments as JSON, or the message content."""
    if raw.tool_calls:
        return json.dumps(raw.tool_calls[0]["args"])
    return raw.text


def _error_details(error: Exception) -> dict[str, Any]:
    """The `error` object of a provider's JSON error body, or {} (Groq: error.body)."""
    body = getattr(error, "body", None)
    if not isinstance(body, dict):
        return {}
    details = body.get("error", body)
    return details if isinstance(details, dict) else {}


def is_schema_mismatch(error: Exception) -> bool:
    """A provider refusing the *model's answer* (not our request): it broke the schema.

    Groq checks tool-call answers on its side and answers HTTP 400 with code
    "tool_use_failed" when the model called no tool or its arguments don't
    match the schema (IIAPP-12). That is a bad answer to repair, like any other.
    """
    details = _error_details(error)
    message = str(details.get("message", "")).lower()
    return details.get("code") == "tool_use_failed" or "tool call validation failed" in message


def failed_generation(error: Exception) -> str | None:
    """What the model wrote, when the provider's error includes it."""
    text = _error_details(error).get("failed_generation")
    return text if isinstance(text, str) and text.strip() else None


def to_llm_error(error: Exception, provider: str) -> LLMError:
    """Turn a provider SDK's exception into our error kinds (by HTTP status or type)."""
    if isinstance(error, LLMError):
        return error
    status = _status_code(error)
    kind = type(error).__name__
    if status == 429 or "RateLimit" in kind or "RESOURCE_EXHAUSTED" in str(error)[:500]:
        return LLMRateLimited(f"{provider} rate limit reached (HTTP 429).")
    if status is not None and (status >= 500 or status == 408):
        return LLMUnavailable(f"{provider} server error (HTTP {status}).")
    if status is not None and 400 <= status < 500:
        return LLMRejected(f"{provider} refused the request (HTTP {status}): {_short(error)}")
    if isinstance(error, TimeoutError | ConnectionError) or any(
        word in kind for word in ("Timeout", "Connect")
    ):
        return LLMUnavailable(f"Could not reach {provider}: {kind}.")
    return LLMError(f"{provider} call failed: {kind}: {_short(error)}")


def _status_code(error: Exception) -> int | None:
    for candidate in (
        getattr(error, "status_code", None),
        getattr(error, "code", None),
        getattr(getattr(error, "response", None), "status_code", None),
    ):
        if isinstance(candidate, int) and 100 <= candidate <= 599:
            return candidate
    return None


def _short(error: Exception) -> str:
    return " ".join(str(error).split())[:MAX_ERROR_MESSAGE] or "no details"


class MockLlm(ChatLlm):
    """The offline mock (LLM_PROVIDER=mock), keeping every request it was asked."""

    def __init__(self, responder: Responder = mock_rca_answer) -> None:
        self.mock = MockChatModel(responder=responder)
        super().__init__(self.mock, provider="mock", model=MOCK_MODEL, max_retries=0)

    @property
    def requests(self) -> list[StructuredRequest]:
        return self.mock.requests


def mock_llm(responder: Responder = mock_rca_answer) -> MockLlm:
    """The offline mock; tests pass a `responder` to script answers."""
    return MockLlm(responder)


def build_chat_model(provider: str, model: str, settings: Settings) -> BaseChatModel:
    """The LangChain chat model for a provider, configured from settings.

    The SDKs' own retries are switched off: ChatLlm retries, and counts the attempts.
    """
    common: dict[str, Any] = {"model": model, "temperature": settings.llm_temperature}
    if provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(
            **common,
            api_key=_secret(settings.groq_api_key),
            max_tokens=settings.llm_max_output_tokens,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
        )
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            **common,
            google_api_key=_secret(settings.google_api_key),
            max_output_tokens=settings.llm_max_output_tokens,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
        )
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            **common,
            base_url=settings.ollama_base_url,
            num_predict=settings.llm_max_output_tokens,
            client_kwargs={"timeout": settings.llm_timeout_seconds},
        )
    raise ValueError(f"Unknown LLM provider: {provider}")


def _secret(value: Any) -> str | None:
    return value.get_secret_value() if value is not None else None


def build_llm(
    settings: Settings, chat_model_factory: Callable[..., BaseChatModel] = build_chat_model
) -> ChatLlm:
    """The chat model configured in settings (.env), with its fallback if one is set."""
    fallback = None
    if settings.llm_fallback_provider and settings.llm_fallback_model:
        fallback = _configured(
            settings.llm_fallback_provider,
            settings.llm_fallback_model,
            settings,
            chat_model_factory,
        )
    if settings.llm_provider == "mock":
        llm = mock_llm()
        llm.fallback = fallback
        return llm
    assert settings.llm_model  # the settings check requires it for real providers
    llm = _configured(settings.llm_provider, settings.llm_model, settings, chat_model_factory)
    llm.fallback = fallback
    return llm


def build_judge_llm(
    settings: Settings, chat_model_factory: Callable[..., BaseChatModel] = build_chat_model
) -> ChatLlm:
    """The evaluation's judge model (EVAL_JUDGE_*, IIAPP-9): the mock unless set."""
    if settings.eval_judge_provider == "mock":
        return mock_llm()
    assert settings.eval_judge_model  # the settings check requires it
    return _configured(
        settings.eval_judge_provider, settings.eval_judge_model, settings, chat_model_factory
    )


def _configured(
    provider: str, model: str, settings: Settings, factory: Callable[..., BaseChatModel]
) -> ChatLlm:
    return ChatLlm(
        factory(provider, model, settings),
        provider=provider,
        model=model,
        method=settings.llm_structured_output or DEFAULT_METHOD[provider],
        max_retries=settings.llm_max_retries,
    )
