"""Investigation routes: start the AI root cause analysis, follow it, read the report."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.investigation import AnswerCreate, InvestigationRead
from app.services.investigation_service import InvestigationService

router = APIRouter(tags=["investigations"])


def get_investigation_service(db: Annotated[Session, Depends(get_db)]) -> InvestigationService:
    return InvestigationService(db)


Service = Annotated[InvestigationService, Depends(get_investigation_service)]
InvestigationId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Investigation id")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Not found"}}


@router.post(
    "/incidents/{incident_id}/investigations",
    status_code=status.HTTP_202_ACCEPTED,
    responses={**NOT_FOUND, 409: {"description": "An investigation is already running"}},
)
@requires(Permission.INVESTIGATION_RUN)
def start_investigation(incident_id: IncidentId, service: Service) -> InvestigationRead:
    """Start the AI analysis of the incident's (redacted) evidence.

    It runs in the background: poll GET /api/investigations/{id} until its
    status is "succeeded" (the report is then included) or "failed".
    """
    return InvestigationRead.from_model(service.start(incident_id))


@router.get("/incidents/{incident_id}/investigations", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def list_investigations(incident_id: IncidentId, service: Service) -> list[InvestigationRead]:
    """The incident's investigations, newest first."""
    return [InvestigationRead.from_model(i) for i in service.list_for_incident(incident_id)]


@router.get("/investigations/{investigation_id}", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_investigation(investigation_id: InvestigationId, service: Service) -> InvestigationRead:
    """An investigation's progress and, once it has succeeded, its RCA report."""
    return InvestigationRead.from_model(service.get(investigation_id))


@router.post(
    "/investigations/{investigation_id}/answer",
    responses={
        **NOT_FOUND,
        409: {"description": "The investigation isn't waiting for an answer"},
        422: {"description": "Not one of the question's options"},
    },
)
@requires(Permission.INVESTIGATION_RUN)
def answer_investigation(
    investigation_id: InvestigationId, body: AnswerCreate, service: Service
) -> InvestigationRead:
    """Answer the question a waiting investigation asks (OPS-64).

    The investigation continues from the step that asked. Poll
    GET /api/investigations/{id} as after starting it. The answer is audited.
    """
    return InvestigationRead.from_model(service.answer(investigation_id, body.option))
