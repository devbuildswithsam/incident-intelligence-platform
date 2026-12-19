"""Root cause routes: list an incident's causes, read one, and change its status.

PATCH .../status is for engineers. It's the only way a status ever changes.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.root_cause import RootCauseRead, StatusChange
from app.services.root_cause_service import RootCauseService

router = APIRouter(tags=["root causes"])


def get_root_cause_service(db: Annotated[Session, Depends(get_db)]) -> RootCauseService:
    return RootCauseService(db)


Service = Annotated[RootCauseService, Depends(get_root_cause_service)]
RootCauseId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Root cause id")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Not found"}}


@router.get("/incidents/{incident_id}/root-causes", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def list_root_causes(incident_id: IncidentId, service: Service) -> list[RootCauseRead]:
    """The incident's root causes (AI-suggested and confirmed alike), oldest first."""
    return [RootCauseRead.model_validate(c) for c in service.list_for_incident(incident_id)]


@router.get("/root-causes/{root_cause_id}", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_root_cause(root_cause_id: RootCauseId, service: Service) -> RootCauseRead:
    return RootCauseRead.model_validate(service.get(root_cause_id))


@router.patch(
    "/root-causes/{root_cause_id}/status",
    responses={
        **NOT_FOUND,
        409: {"description": "Same status, or a transition that isn't allowed"},
        422: {"description": "Confirmed and Rejected need a note"},
    },
)
@requires(Permission.ROOTCAUSE_CONFIRM)
def change_root_cause_status(
    root_cause_id: RootCauseId, data: StatusChange, service: Service
) -> RootCauseRead:
    """Move a root cause to another status (engineers only; recorded in the audit log).

    Allowed: suspected → under_investigation / confirmed / rejected;
    under_investigation → suspected / confirmed / rejected;
    confirmed or rejected → under_investigation (reopen).
    """
    return RootCauseRead.model_validate(
        service.change_status(root_cause_id, data.status, data.note)
    )
