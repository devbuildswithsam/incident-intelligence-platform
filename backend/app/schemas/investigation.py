"""Pydantic schemas for investigations and RCA reports returned by the API (OPS-28)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.citations import CitationCheck
from app.ai.rca_schema import RcaReport
from app.models.investigation import Investigation
from app.models.job import JobStatus
from app.schemas.guardrails import GuardrailEntry
from app.schemas.job import JobStepRead
from app.schemas.mcp import McpToolCallRead
from app.schemas.root_cause import RootCauseRead


class RcaReportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    schema_version: str
    prompt_version: str
    provider: str
    model: str
    evidence_hash: str
    repaired: bool
    created_at: datetime
    content: RcaReport
    # Share of cited IDs found in the evidence pack, and which claims are unsupported.
    citation_score: float | None
    citation_check: CitationCheck | None


class RetrievedItemRead(BaseModel):
    """A passage or past incident the investigation found (OPS-42). `text` is the
    redacted text the model was shown, so the UI can open exactly that."""

    evidence_id: str
    kind: Literal["document", "incident"]
    title: str
    where: str
    text: str
    score: float
    document_id: int | None = None
    chunk_index: int | None = None
    incident_id: int | None = None
    external_ref: str | None = None
    has_resolution: bool = False


class RetrievalStepRead(BaseModel):
    status: Literal["ok", "none_found", "skipped"]
    message: str
    query: str | None = None
    items: list[RetrievedItemRead] = []
    excluded: list[dict[str, str]] = []


class RetrievalRead(BaseModel):
    """What "search knowledge" and "find similar incidents" found, and what went
    into the evidence pack (`in_pack`; `left_out` didn't fit the size budget)."""

    knowledge_search: RetrievalStepRead | None = None
    similar_incidents: RetrievalStepRead | None = None
    budget_chars: int = 0
    used_chars: int = 0
    in_pack: list[str] = []
    left_out: list[str] = []


class EvidenceGapRead(BaseModel):
    kind: str
    description: str
    how_to_get: str | None = None


class EvidenceCheckRead(BaseModel):
    """What the investigation had to work with, and the gaps found (OPS-62).
    Written by rules, not by the AI (app/preprocessing/evidence_check.py)."""

    level: Literal["none", "thin", "enough"]
    parsed_files: int = 0
    pending_files: list[str] = []
    failed_files: list[str] = []
    error_lines: int = 0
    error_groups: int = 0
    markers: int = 0
    knowledge_documents: int = 0
    gaps: list[EvidenceGapRead] = []


class AttemptRead(BaseModel):
    """One of the two attempts of an investigation with a second pass (OPS-63)."""

    number: int  # 1 or 2
    provider: str | None = None
    model: str | None = None
    citation_score: float | None = None
    claims: int | None = None
    unsupported_claims: int | None = None
    kept: bool  # True: this attempt is the investigation's report
    extra_lines: int | None = None  # attempt 2: log lines added for it
    error: str | None = None  # attempt 2 failed (the first report was kept)
    # The report that was not kept, and its citation check (None for the kept one:
    # that is `report`).
    report: RcaReport | None = None
    citation_check: CitationCheck | None = None


class QuestionOptionRead(BaseModel):
    id: str
    label: str


class QuestionRead(BaseModel):
    """What a waiting investigation asks the engineer (OPS-64)."""

    step: str
    question: str
    options: list[QuestionOptionRead]
    default: str  # chosen automatically at the deadline
    asked_at: datetime
    deadline: datetime


class AnswerCreate(BaseModel):
    """The engineer's answer: one of the question's option ids."""

    option: str = Field(min_length=1, max_length=50)


class ToolEvidenceRead(BaseModel):
    """OPS-71: which tool results went into the evidence pack."""

    budget_chars: int
    used_chars: int
    in_pack: list[str]  # EV-TOOL IDs the model was shown
    left_out: list[str]  # answered, but didn't fit


class InvestigationRead(BaseModel):
    """An investigation, its progress (from its job) and, once done, its report."""

    id: int
    incident_id: int
    created_by: str
    created_at: datetime
    prompt_version: str
    # IIAPP-7: "single" or "multi" (which agents ran it, see `steps`).
    agent_mode: str
    # IIAPP-8: what the guardrails removed from the evidence or the report, and why.
    guardrails: list[GuardrailEntry] = []
    provider: str | None
    model: str | None
    evidence_hash: str | None
    evidence_chars: int | None
    evidence_truncated: bool | None
    # OPS-42: None for rca_v1 investigations and older ones.
    retrieval: RetrievalRead | None
    # OPS-62: None for investigations made before the evidence check.
    evidence_check: EvidenceCheckRead | None = None
    # OPS-63: both attempts when a weak first report got a second pass, else None.
    attempts: list[AttemptRead] | None = None
    # OPS-64: the open question while the status is "waiting", else None.
    question: QuestionRead | None = None
    # OPS-71: the external tool calls it made, and which results the model saw.
    tool_calls: list[McpToolCallRead] = []
    tool_evidence: ToolEvidenceRead | None = None
    job_id: int | None
    status: JobStatus | None
    error: str | None
    steps: list[JobStepRead]
    report: RcaReportRead | None
    root_causes: list[RootCauseRead]

    @classmethod
    def from_model(cls, investigation: Investigation) -> "InvestigationRead":
        job = investigation.job
        report = investigation.report
        return cls(
            id=investigation.id,
            incident_id=investigation.incident_id,
            created_by=investigation.created_by,
            created_at=investigation.created_at,
            prompt_version=investigation.prompt_version,
            agent_mode=investigation.agent_mode,
            guardrails=[GuardrailEntry(**entry) for entry in investigation.guardrails or []],
            provider=investigation.provider,
            model=investigation.model,
            evidence_hash=investigation.evidence_hash,
            evidence_chars=investigation.evidence_chars,
            evidence_truncated=investigation.evidence_truncated,
            retrieval=(
                RetrievalRead.model_validate(investigation.retrieval)
                if investigation.retrieval
                else None
            ),
            evidence_check=(
                EvidenceCheckRead.model_validate(investigation.evidence_check)
                if investigation.evidence_check
                else None
            ),
            attempts=(
                [AttemptRead.model_validate(a) for a in investigation.attempts]
                if investigation.attempts
                else None
            ),
            question=(
                QuestionRead.model_validate(job.question)
                if job and job.status == JobStatus.WAITING and job.question
                else None
            ),
            tool_calls=[McpToolCallRead.model_validate(c) for c in investigation.tool_calls],
            tool_evidence=(
                ToolEvidenceRead.model_validate(investigation.tool_evidence)
                if investigation.tool_evidence
                else None
            ),
            job_id=investigation.job_id,
            status=job.status if job else None,
            error=job.error if job else None,
            steps=[JobStepRead.model_validate(step) for step in job.steps] if job else [],
            report=RcaReportRead.model_validate(report) if report else None,
            root_causes=[RootCauseRead.model_validate(c) for c in investigation.root_causes],
        )
