"""Chat models through LangChain (ADR 0019): one client, any provider, an offline mock."""

from app.ai.llm.client import (
    ChatLlm,
    MockLlm,
    build_chat_model,
    build_judge_llm,
    build_llm,
    mock_llm,
    to_llm_error,
)
from app.ai.llm.mock import MOCK_MODEL, MockChatModel, mock_kb_answer, mock_rca_answer
from app.ai.llm.request import LLMResponse, StructuredRequest

__all__ = [
    "MOCK_MODEL",
    "ChatLlm",
    "LLMResponse",
    "MockChatModel",
    "MockLlm",
    "StructuredRequest",
    "build_chat_model",
    "build_judge_llm",
    "build_llm",
    "mock_kb_answer",
    "mock_llm",
    "mock_rca_answer",
    "to_llm_error",
]
