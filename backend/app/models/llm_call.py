"""The `llm_calls` table: one row per call to a language model.

What it cost, how long it took, which model and prompt version answered and
whether it worked, so problems and spending can be checked later (spec
Module 8, "LLM observability"). Prompts and answers are deliberately NOT
stored here: the prompt is rebuilt from the evidence, and the validated
answer is saved with the investigation.
"""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LlmCallStatus(StrEnum):
    OK = "ok"
    ERROR = "error"


class LlmCall(Base):
    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    provider: Mapped[str] = mapped_column(String(100))  # "mock", "api.groq.com", ...
    model: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(String(50))  # "rca", "connection_check", ...
    prompt_version: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[LlmCallStatus] = mapped_column(
        Enum(
            LlmCallStatus,
            name="status",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        )
    )
    # For failed calls: the error class ("rate_limited", "unavailable", ...)
    # and a short message (never the prompt, never the API key).
    error_kind: Mapped[str | None] = mapped_column(String(30))
    error_message: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer)  # including retries
    # IIAPP-9: the LangSmith run ID when this call was traced, so an engineer's
    # feedback on the report can be attached to the trace. None: not traced.
    trace_run_id: Mapped[str | None] = mapped_column(String(36))
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    # From the LLM_PRICES setting; None when the model has no price there.
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # What the call was for. Deleting an investigation or a job keeps the
    # record of what its calls cost.
    investigation_id: Mapped[int | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), index=True
    )
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), index=True
    )

    def __repr__(self) -> str:
        return f"<LlmCall {self.id} {self.provider}/{self.model} {self.status}>"
