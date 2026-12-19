"""The RCA report format: what the LLM must answer, as Pydantic models.

One definition used everywhere: the prompt shows it to the model, the
validate step parses the answer with it, the database stores it and the UI
renders it (ADR 0008).

    RcaReport
    ├── summary
    ├── timeline[]           { time, description, evidence_ids[] }
    ├── findings[]           { statement, evidence_ids[] }            facts
    ├── suspected_causes[]   { title, explanation, confidence,         hypotheses
    │                          status="suspected", evidence_ids[] }
    ├── missing_evidence[]   { description, how_to_get? }
    └── recommended_checks[] { action, reason?, evidence_ids[] }

The model's answer is untrusted text, so every field has a length limit and
unknown fields are rejected. Here an evidence ID only has to be well-formed;
whether it exists and belongs to the incident is checked separately
(OPS-29), so a wrong ID is flagged instead of rejecting the whole report.
"""

from typing import Annotated, ClassVar, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)

from app.evidence.ids import InvalidEvidenceId, parse_evidence_id

# Stored with every report. Bump it when the format changes, so older
# reports can still be read.
RCA_SCHEMA_VERSION = "1"

MAX_IDS_PER_ITEM = 20

Confidence = Literal["low", "medium", "high"]


def _well_formed_id(value: str) -> str:
    try:
        return str(parse_evidence_id(value))  # also normalises spaces around it
    except InvalidEvidenceId as error:
        raise ValueError(str(error)) from error


def _unique(ids: list[str]) -> list[str]:
    """Drop repeated IDs, keeping the first-seen order."""
    return list(dict.fromkeys(ids))


EvidenceId = Annotated[str, AfterValidator(_well_formed_id)]
EvidenceIds = Annotated[
    list[EvidenceId],
    Field(max_length=MAX_IDS_PER_ITEM),
    AfterValidator(_unique),
]


def Text(max_length: int, min_length: int = 1):  # noqa: N802  (reads like a type)
    """A required text: surrounding spaces removed, then between the limits."""
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length),
    ]


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


def OptionalText(max_length: int):  # noqa: N802
    """An optional text. Blank counts as missing."""
    return Annotated[Text(max_length) | None, BeforeValidator(_blank_to_none), Field(default=None)]


class _Strict(BaseModel):
    # A misspelt or invented field is an error, not silently dropped.
    model_config = ConfigDict(extra="forbid")


class TimelineItem(_Strict):
    time: AwareDatetime  # must include a time zone, e.g. "2026-10-02T03:20:41Z"
    description: Text(500)
    evidence_ids: EvidenceIds = []


class Finding(_Strict):
    """Something the evidence shows (a fact), not an explanation."""

    statement: Text(1000)
    evidence_ids: EvidenceIds = []


class SuspectedCause(_Strict):
    """A possible root cause (a hypothesis). The AI may only ever say "suspected"."""

    title: Text(200, min_length=3)
    explanation: Text(2000)
    confidence: Confidence
    # Only engineers change the status, on the saved root cause (OPS-30).
    status: Literal["suspected"] = "suspected"
    evidence_ids: EvidenceIds = []


class MissingEvidence(_Strict):
    description: Text(500)
    how_to_get: OptionalText(500)


class RecommendedCheck(_Strict):
    action: Text(500)
    reason: OptionalText(1000)
    evidence_ids: EvidenceIds = []


class RcaReport(_Strict):
    schema_name: ClassVar[str] = "rca_report"  # run name in traces; the mock answers by it

    summary: Text(2000)
    timeline: list[TimelineItem] = Field(default=[], max_length=50)
    findings: list[Finding] = Field(default=[], max_length=30)
    suspected_causes: list[SuspectedCause] = Field(default=[], max_length=10)
    missing_evidence: list[MissingEvidence] = Field(default=[], max_length=20)
    recommended_checks: list[RecommendedCheck] = Field(default=[], max_length=20)

    def cited_evidence_ids(self) -> list[str]:
        """Every evidence ID cited anywhere in the report, first-seen order."""
        items: list[TimelineItem | Finding | SuspectedCause | RecommendedCheck] = [
            *self.timeline,
            *self.findings,
            *self.suspected_causes,
            *self.recommended_checks,
        ]
        return _unique([evidence_id for item in items for evidence_id in item.evidence_ids])
