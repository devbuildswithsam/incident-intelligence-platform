"""API shapes for evidence: resolved IDs, the timeline and the evidence summary."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from app.models.log_entry import LogLevel
from app.schemas.error_group import ErrorGroupRead
from app.schemas.mcp import McpToolCallRead
from app.schemas.timeline_marker import MarkerRead


class LogEntryEvidence(BaseModel):
    """A log entry, for an engineer checking a citation.

    Includes `raw` (the original, unredacted text): this is for people using
    our own UI, never for sending to an LLM.
    """

    log_file_id: int
    file_name: str
    line_no: int
    end_line_no: int
    timestamp: datetime | None
    level: LogLevel | None
    service: str | None
    host: str | None
    logger: str | None
    message: str
    trace_id: str | None
    request_id: str | None
    transaction_id: str | None
    stack_trace: str | None
    attributes: dict[str, Any]
    raw: str


class EvidenceRead(BaseModel):
    evidence_id: str
    # "incident" (EV-INC-<number>, OPS-41): incident_id is that incident; read it
    # with GET /api/incidents/{incident_id}.
    # "tool_result" (EV-TOOL-<id>, OPS-71): what an external MCP tool answered
    # during one of this incident's investigations (redacted).
    kind: Literal["log_entry", "error_group", "timeline_marker", "incident", "tool_result"]
    incident_id: int
    log_entry: LogEntryEvidence | None = None
    error_group: ErrorGroupRead | None = None
    marker: MarkerRead | None = None
    tool_call: McpToolCallRead | None = None


class TimelineEventRead(BaseModel):
    time: datetime
    kind: str
    title: str
    evidence_ids: list[str]


class EvidenceSummaryRead(BaseModel):
    incident_id: int
    text: str  # what P3 will put in the prompt (redacted)
    data: dict[str, Any]  # the same content as JSON
    size_chars: int
    max_chars: int
    truncated: bool
    groups_included: int
    groups_omitted: int
    redaction_counts: dict[str, int]
    evidence_ids: list[str]  # every ID used in `text`
