"""Feedback and resolution routes (OPS-33): rate a report, record what fixed the incident."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.feedback import (
    FeedbackCreate,
    FeedbackRead,
    PromptFeedbackSummary,
    ResolutionRead,
    ResolutionSave,
)
from app.services.feedback_service import FeedbackService

router = APIRouter(tags=["feedback"])


def get_feedback_service(db: Annotated[Session, Depends(get_db)]) -> FeedbackService:
    return FeedbackService(db)


Service = Annotated[FeedbackService, Depends(get_feedback_service)]
ReportId = Annotated[int, Path(ge=1, le=2_147_483_647, description="RCA report id")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Not found"}}


@router.post(
    "/rca-reports/{report_id}/feedback", status_code=status.HTTP_201_CREATED, responses=NOT_FOUND
)
@requires(Permission.INCIDENT_WRITE)
def add_feedback(report_id: ReportId, data: FeedbackCreate, service: Service) -> FeedbackRead:
    """Rate a report: useful, partly or not useful, with an optional comment."""
    return FeedbackRead.model_validate(service.add_feedback(report_id, data))


@router.get("/rca-reports/{report_id}/feedback", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def list_feedback(report_id: ReportId, service: Service) -> list[FeedbackRead]:
    return [FeedbackRead.model_validate(f) for f in service.list_feedback(report_id)]


@router.get("/feedback/summary")
@requires(Permission.INCIDENT_READ)
def feedback_summary(service: Service) -> list[PromptFeedbackSummary]:
    """Ratings per prompt version: is a new prompt better than the old one?"""
    return service.summary_by_prompt()


@router.get("/incidents/{incident_id}/resolution", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_resolution(incident_id: IncidentId, service: Service) -> ResolutionRead | None:
    """The incident's validated resolution, or null if there is none yet."""
    resolution = service.get_resolution(incident_id)
    return ResolutionRead.model_validate(resolution) if resolution else None


@router.put(
    "/incidents/{incident_id}/resolution",
    responses={
        **NOT_FOUND,
        409: {"description": "The linked root cause isn't confirmed"},
        422: {"description": "Invalid text, or a root cause of another incident"},
    },
)
@requires(Permission.INCIDENT_WRITE)
def save_resolution(
    incident_id: IncidentId, data: ResolutionSave, service: Service
) -> ResolutionRead:
    """Create or replace what actually fixed the incident (engineers only)."""
    return ResolutionRead.model_validate(service.save_resolution(incident_id, data))
