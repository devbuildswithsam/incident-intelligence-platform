"""Error group routes: the incident's errors, grouped and ranked."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.error_group import ErrorGroupRead
from app.services.error_grouping_service import ErrorGroupingService

router = APIRouter(prefix="/incidents/{incident_id}/error-groups", tags=["logs"])


def get_error_grouping_service(db: Annotated[Session, Depends(get_db)]) -> ErrorGroupingService:
    return ErrorGroupingService(db)


Service = Annotated[ErrorGroupingService, Depends(get_error_grouping_service)]


@router.get("", responses={404: {"description": "Incident not found"}})
@requires(Permission.INCIDENT_READ)
def list_error_groups(
    incident_id: IncidentId,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[ErrorGroupRead]:
    """The incident's error groups: spikes first, then the most frequent.

    Recomputed after each log upload. `sample_evidence_ids` name the sample
    entries' file and line (EV-LOG-<file>:<line>).
    """
    groups = service.list_for_incident(incident_id, limit)
    samples = service.sample_evidence_ids(groups)
    return [
        ErrorGroupRead.model_validate(group).model_copy(
            update={"sample_evidence_ids": samples[group.id]}
        )
        for group in groups
    ]
