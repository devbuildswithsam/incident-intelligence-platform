"""Evidence routes: look up an evidence ID, an incident's timeline and summary."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.error_group import ErrorGroupRead
from app.schemas.evidence import (
    EvidenceRead,
    EvidenceSummaryRead,
    LogEntryEvidence,
    TimelineEventRead,
)
from app.schemas.mcp import McpToolCallRead
from app.schemas.timeline_marker import MarkerRead
from app.services.evidence_service import EvidenceService

router = APIRouter(tags=["evidence"])


def get_evidence_service(db: Annotated[Session, Depends(get_db)]) -> EvidenceService:
    return EvidenceService(db)


Service = Annotated[EvidenceService, Depends(get_evidence_service)]
EvidenceId = Annotated[
    str,
    Path(
        max_length=80,
        description=(
            "For example EV-LOG-12:47, EV-GRP-7-3f2a9c01b4de, EV-MRK-5, EV-INC-10011 or EV-TOOL-3"
        ),
    ),
]
INCIDENT_NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Incident not found"}}


@router.get(
    "/evidence/{evidence_id}",
    responses={
        404: {"description": "No record with this ID"},
        422: {"description": "Not a valid evidence ID"},
    },
)
@requires(Permission.INCIDENT_READ)
def get_evidence(evidence_id: EvidenceId, service: Service) -> EvidenceRead:
    """The record behind an evidence ID: a log entry, an error group, a marker, or
    (EV-INC-<number>) a whole incident cited as a similar past incident."""
    found = service.resolve(evidence_id)
    log_entry = None
    if found.log_entry is not None and found.log_file is not None:
        entry = found.log_entry
        log_entry = LogEntryEvidence.model_validate(
            {
                **{
                    key: getattr(entry, key)
                    for key in LogEntryEvidence.model_fields
                    if key != "file_name"
                },
                "file_name": found.log_file.original_name,
            }
        )
    error_group = None
    if found.error_group is not None:
        error_group = ErrorGroupRead.model_validate(found.error_group).model_copy(
            update={"sample_evidence_ids": service.sample_evidence_ids(found.error_group)}
        )
    return EvidenceRead(
        evidence_id=found.evidence_id,
        kind=found.kind,  # type: ignore[arg-type]
        incident_id=found.incident_id,
        log_entry=log_entry,
        error_group=error_group,
        marker=MarkerRead.model_validate(found.marker) if found.marker is not None else None,
        tool_call=(
            McpToolCallRead.model_validate(found.tool_call) if found.tool_call is not None else None
        ),
    )


@router.get("/incidents/{incident_id}/timeline", responses=INCIDENT_NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_timeline(incident_id: IncidentId, service: Service) -> list[TimelineEventRead]:
    """What happened when: incident times, first errors, spikes, changes, recovery."""
    return [
        TimelineEventRead(
            time=event.time, kind=event.kind, title=event.title, evidence_ids=event.evidence_ids
        )
        for event in service.timeline(incident_id)
    ]


@router.get("/incidents/{incident_id}/evidence-summary", responses=INCIDENT_NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_evidence_summary(incident_id: IncidentId, service: Service) -> EvidenceSummaryRead:
    """The compact, redacted pack that will be sent to the LLM (from P3)."""
    summary = service.summary(incident_id)
    return EvidenceSummaryRead(
        incident_id=incident_id,
        text=summary.text,
        data=summary.data,
        size_chars=summary.size_chars,
        max_chars=summary.max_chars,
        truncated=summary.truncated,
        groups_included=summary.groups_included,
        groups_omitted=summary.groups_omitted,
        redaction_counts=summary.redaction_counts,
        evidence_ids=summary.evidence_ids,
    )
