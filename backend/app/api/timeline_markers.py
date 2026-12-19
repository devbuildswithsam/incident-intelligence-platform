"""Timeline marker routes: add, list and delete an incident's markers."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.timeline_marker import MarkerCreate, MarkerRead
from app.services.timeline_marker_service import TimelineMarkerService

router = APIRouter(prefix="/incidents/{incident_id}/markers", tags=["timeline"])


def get_marker_service(db: Annotated[Session, Depends(get_db)]) -> TimelineMarkerService:
    return TimelineMarkerService(db)


Service = Annotated[TimelineMarkerService, Depends(get_marker_service)]
MarkerId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Timeline marker id")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Not found"}}


@router.post("", status_code=status.HTTP_201_CREATED, responses=NOT_FOUND)
@requires(Permission.INCIDENT_WRITE)
def create_marker(incident_id: IncidentId, data: MarkerCreate, service: Service) -> MarkerRead:
    """Add a change (deployment, config change, other) to the incident's timeline."""
    return MarkerRead.model_validate(service.create(incident_id, data))


@router.get("", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def list_markers(incident_id: IncidentId, service: Service) -> list[MarkerRead]:
    """The incident's markers, in time order."""
    return [MarkerRead.model_validate(m) for m in service.list_for_incident(incident_id)]


@router.delete(
    "/{marker_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=NOT_FOUND,
)
@requires(Permission.INCIDENT_WRITE)
def delete_marker(incident_id: IncidentId, marker_id: MarkerId, service: Service) -> Response:
    """Delete a marker. The audit log keeps what it said."""
    service.delete(incident_id, marker_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
