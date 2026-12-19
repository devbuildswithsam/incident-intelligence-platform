"""Similar past incidents (OPS-41). All logic is in SimilarIncidentService."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.similar_incident import SimilarIncidentsResponse
from app.services.similar_incident_service import SimilarIncidentService

router = APIRouter(tags=["incidents"])


def get_similar_incident_service(db: Annotated[Session, Depends(get_db)]) -> SimilarIncidentService:
    return SimilarIncidentService(db)


Service = Annotated[SimilarIncidentService, Depends(get_similar_incident_service)]


@router.get(
    "/incidents/{incident_id}/similar",
    responses={
        404: {"description": "Incident not found"},
        503: {"description": "The embedding provider can't be reached"},
    },
)
@requires(Permission.INCIDENT_READ)
def get_similar_incidents(
    incident_id: IncidentId,
    service: Service,
    top_k: Annotated[int | None, Query(ge=1, le=20)] = None,
) -> SimilarIncidentsResponse:
    """The past incidents most similar to this one, best first, each with its
    `EV-INC-<number>` evidence ID, its validated resolution (summary) and its
    confirmed root cause. The incident itself is never listed.

    `score` = cosine `similarity` of the two incidents' redacted profiles (active
    embedding configuration only) + `resolution_boost` for an incident with a
    validated resolution (SIMILAR_INCIDENTS_RESOLUTION_BOOST). Incidents below
    SIMILAR_INCIDENTS_MIN_SCORE are left out. `status`: `ok`, `no_matches` or
    `reindexing`."""
    return SimilarIncidentsResponse.from_outcome(service.similar(incident_id, top_k))
