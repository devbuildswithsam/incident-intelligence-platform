"""The `investigations` and `rca_reports` tables (OPS-28).

An investigation is one run of the AI analysis for an incident: it has a
background job (its progress) and, when it succeeds, one RCA report. Running
it again creates a new investigation, so earlier reports are kept and can be
compared.

A report records exactly what produced it: the RCA schema version, the
prompt version, the provider and model, and a hash of the evidence summary
the model saw. Two reports with the same evidence hash were made from the
same evidence.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.job import Job
from app.models.mcp_tool_call import McpToolCall
from app.models.root_cause import RootCause

# The report written without a model when an investigation has nothing to
# analyse (OPS-62): no AI analysis, so nothing to draft actions from.
NO_ANALYSIS_PROVIDER = "incident-intelligence"
NO_ANALYSIS_MODEL = "evidence-check"


class Investigation(Base):
    __tablename__ = "investigations"
    __table_args__ = (
        CheckConstraint("agent_mode IN ('single', 'multi')", name="investigation_agent_mode"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    # The job that runs it (status and step progress live there).
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), unique=True
    )
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    prompt_version: Mapped[str] = mapped_column(String(50))
    # IIAPP-7: "single" (one agent) or "multi" (supervisor + agents), from AGENT_MODE.
    agent_mode: Mapped[str] = mapped_column(String(10), server_default="single")
    # IIAPP-8: what the guardrails removed or redacted, with the reason (shown
    # to the engineer). None: nothing (or made before the guardrails).
    guardrails: Mapped[list | None] = mapped_column(JSONB)
    # Filled in while it runs.
    provider: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(200))
    evidence_hash: Mapped[str | None] = mapped_column(String(64))  # SHA-256, hex
    evidence_chars: Mapped[int | None] = mapped_column(Integer)
    evidence_truncated: Mapped[bool | None] = mapped_column(Boolean)
    # OPS-42: what the knowledge search and the similar-incident search found,
    # and the passages and past incidents the model was shown (redacted).
    # None for rca_v1 investigations and those made before OPS-42.
    retrieval: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # OPS-62: what the investigation had to work with and the gaps found
    # (app/preprocessing/evidence_check.py). None before OPS-62.
    evidence_check: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # OPS-63: when a weak first report got a second pass, both attempts (their
    # scores, which one was kept, and the report that wasn't kept). None when
    # there was no second pass.
    attempts: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # OPS-71: the external tool results (EV-TOOL-<id>) the model was shown and
    # those left out for lack of room. None when no external tool was called.
    tool_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    job: Mapped[Job | None] = relationship(lazy="joined")
    report: Mapped["RcaReportRecord | None"] = relationship(
        back_populates="investigation", uselist=False, lazy="selectin"
    )
    # The suspected causes it proposed (OPS-30), in report order.
    root_causes: Mapped[list["RootCause"]] = relationship(
        lazy="selectin", order_by="RootCause.report_index", viewonly=True
    )
    # The external MCP tool calls it made (OPS-71), in call order.
    tool_calls: Mapped[list["McpToolCall"]] = relationship(
        lazy="selectin", order_by="McpToolCall.id", viewonly=True
    )

    def __repr__(self) -> str:
        return f"<Investigation {self.id} incident={self.incident_id}>"


class RcaReportRecord(Base):
    """A validated RCA report (the content follows app/ai/rca_schema.py)."""

    __tablename__ = "rca_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    investigation_id: Mapped[int] = mapped_column(
        ForeignKey("investigations.id", ondelete="CASCADE"), unique=True
    )
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    schema_version: Mapped[str] = mapped_column(String(20))
    prompt_version: Mapped[str] = mapped_column(String(50))
    provider: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(200))
    evidence_hash: Mapped[str] = mapped_column(String(64))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # True if the first answer was invalid and the repair attempt fixed it.
    repaired: Mapped[bool] = mapped_column(Boolean, default=False)
    # Citation check (OPS-29): share of cited IDs found in the evidence pack
    # (None if nothing was cited), and the per-item result (app/ai/citations.py).
    citation_score: Mapped[float | None] = mapped_column(Float)
    citation_check: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    investigation: Mapped[Investigation] = relationship(back_populates="report")

    def __repr__(self) -> str:
        return f"<RcaReportRecord {self.id} investigation={self.investigation_id}>"
