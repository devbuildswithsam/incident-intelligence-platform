"""What a structured model call asks for, and what comes back."""

from dataclasses import dataclass

from langchain_core.messages import BaseMessage
from pydantic import BaseModel


@dataclass(frozen=True)
class StructuredRequest:
    """Ask for one answer that follows `schema`, a Pydantic model.

    The schema class names itself with a `schema_name` class attribute
    ("rca_report", "kb_answer", ...): used as the trace's run name and by the mock.
    """

    messages: list[BaseMessage]
    schema: type[BaseModel] | None

    @property
    def name(self) -> str:
        return getattr(self.schema, "schema_name", "answer")


@dataclass(frozen=True)
class LLMResponse:
    text: str  # the raw answer (JSON); the caller validates it against the schema
    provider: str  # which provider answered (the fallback's, if it was used)
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    attempts: int = 1  # every try, including retries and the fallback's
