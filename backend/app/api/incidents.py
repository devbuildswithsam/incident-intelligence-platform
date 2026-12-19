"""Incident routes: HTTP in, HTTP out. All rules live in IncidentService.

Responses are converted to schemas (IncidentRead ...) inside each route, while
the database session is still open, so no lazy loading happens after it closes.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.audit import AuditEventRead
from app.schemas.incident import (
    IncidentCreate,
    IncidentListParams,
    IncidentListResponse,
    IncidentRead,
    IncidentUpdate,
)
from app.services.incident_service import IncidentService

router = APIRouter(prefix="/incidents", tags=["incidents"])


def get_incident_service(db: Annotated[Session, Depends(get_db)]) -> IncidentService:
    return IncidentService(db)


Service = Annotated[IncidentService, Depends(get_incident_service)]
# Postgres INTEGER limit: bigger numbers can't be an incident id, so they're a
# clean 422 instead of a database error.
IncidentId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Internal incident id")]

NOT_FOUND = {404: {"description": "Incident not found"}}


@router.post("", status_code=status.HTTP_201_CREATED, response_model=IncidentRead)
@requires(Permission.INCIDENT_WRITE)
def create_incident(data: IncidentCreate, service: Service) -> IncidentRead:
    """Create an incident. It starts as **New** and gets the next INC- code."""
    return IncidentRead.model_validate(service.create(data))


@router.get("", response_model=IncidentListResponse)
@requires(Permission.INCIDENT_READ)
def list_incidents(
    params: Annotated[IncidentListParams, Query()], service: Service
) -> IncidentListResponse:
    """Search, filter, sort and page through incidents."""
    incidents, total = service.search(params)
    return IncidentListResponse(
        items=[IncidentRead.model_validate(incident) for incident in incidents],
        total=total,
        page=params.page,
        page_size=params.page_size,
    )


@router.get("/{incident_id}", response_model=IncidentRead, responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_incident(incident_id: IncidentId, service: Service) -> IncidentRead:
    return IncidentRead.model_validate(service.get(incident_id))


@router.patch("/{incident_id}", response_model=IncidentRead, responses=NOT_FOUND)
@requires(Permission.INCIDENT_WRITE)
def update_incident(
    incident_id: IncidentId, data: IncidentUpdate, service: Service
) -> IncidentRead:
    """Change only the fields sent. Resolving fills in `resolved_at`;
    reopening clears it (unless you send `resolved_at` yourself)."""
    return IncidentRead.model_validate(service.update(incident_id, data))


@router.get("/{incident_id}/audit", response_model=list[AuditEventRead], responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_incident_audit(incident_id: IncidentId, service: Service) -> list[AuditEventRead]:
    """Everything that happened to this incident, oldest first: its own changes,
    log uploads and parse results, and timeline markers added or deleted."""
    return [AuditEventRead.model_validate(event) for event in service.history(incident_id)]
