"""Pending action routes (OPS-31): draft, edit, approve, reject and execute.

Nothing is sent to another system unless an engineer approved it first.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.investigations import InvestigationId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.pending_action import ActionCreate, ActionEdit, ActionReject, PendingActionRead
from app.services.action_service import ActionService

router = APIRouter(tags=["actions"])


def get_action_service(db: Annotated[Session, Depends(get_db)]) -> ActionService:
    return ActionService(db)


Service = Annotated[ActionService, Depends(get_action_service)]
ActionId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Pending action id")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Not found"}}
WRONG_STATUS: dict[int | str, dict[str, str]] = {
    **NOT_FOUND,
    409: {"description": "Not allowed in the action's current status"},
}


def _read(action) -> PendingActionRead:
    return PendingActionRead.model_validate(action)


@router.get("/incidents/{incident_id}/actions", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def list_actions(incident_id: IncidentId, service: Service) -> list[PendingActionRead]:
    """The incident's pending actions (all statuses), newest first."""
    return [_read(a) for a in service.list_for_incident(incident_id)]


@router.post(
    "/incidents/{incident_id}/actions",
    status_code=status.HTTP_201_CREATED,
    responses=NOT_FOUND,
)
@requires(Permission.ACTION_CREATE)
def create_action(
    incident_id: IncidentId, data: ActionCreate, service: Service
) -> PendingActionRead:
    """Draft an action by hand. It still needs approval before it can be executed."""
    return _read(service.create(incident_id, data.type, data.payload))


@router.post(
    "/investigations/{investigation_id}/draft-actions",
    status_code=status.HTTP_201_CREATED,
    responses={**NOT_FOUND, 409: {"description": "The investigation has no report yet"}},
)
@requires(Permission.ACTION_CREATE)
def draft_actions(investigation_id: InvestigationId, service: Service) -> list[PendingActionRead]:
    """Let the AI draft a work note and a Jira defect from the investigation's report."""
    return [_read(a) for a in service.draft_from_investigation(investigation_id)]


@router.get("/actions/{action_id}", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_action(action_id: ActionId, service: Service) -> PendingActionRead:
    return _read(service.get(action_id))


@router.patch("/actions/{action_id}", responses=WRONG_STATUS)
@requires(Permission.ACTION_CREATE)
def edit_action(action_id: ActionId, data: ActionEdit, service: Service) -> PendingActionRead:
    """Change a draft's payload (only while it's a draft)."""
    return _read(service.edit(action_id, data.payload))


@router.post("/actions/{action_id}/approve", responses=WRONG_STATUS)
@requires(Permission.ACTION_APPROVE)
def approve_action(action_id: ActionId, service: Service) -> PendingActionRead:
    return _read(service.approve(action_id))


@router.post("/actions/{action_id}/reject", responses=WRONG_STATUS)
@requires(Permission.ACTION_APPROVE)
def reject_action(action_id: ActionId, data: ActionReject, service: Service) -> PendingActionRead:
    return _read(service.reject(action_id, data.note))


@router.post("/actions/{action_id}/execute", responses=WRONG_STATUS)
@requires(Permission.ACTION_EXECUTE)
def execute_action(action_id: ActionId, service: Service) -> PendingActionRead:
    """Send an **approved** action to its system (M1: the mock executor). 409 otherwise."""
    return _read(service.execute(action_id))
