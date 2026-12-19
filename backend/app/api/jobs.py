"""Background job routes: check a job's progress, list recent jobs, retry a failed one."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.schemas.job import JobRead
from app.services.job_service import JobService

router = APIRouter(prefix="/jobs", tags=["jobs"])


def get_job_service(db: Annotated[Session, Depends(get_db)]) -> JobService:
    return JobService(db)


Service = Annotated[JobService, Depends(get_job_service)]
JobId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Job id")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Job not found"}}


@router.get("")
@requires(Permission.INCIDENT_READ)
def list_jobs(
    service: Service,
    incident_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[JobRead]:
    """Recent jobs, newest first (optionally one incident's)."""
    return [JobRead.model_validate(job) for job in service.list_recent(incident_id, limit)]


@router.get("/{job_id}", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_job(job_id: JobId, service: Service) -> JobRead:
    """A job's status and step progress. Poll it (every second or two) while it runs."""
    return JobRead.model_validate(service.get(job_id))


@router.post(
    "/{job_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    responses={**NOT_FOUND, 409: {"description": "The job hasn't failed"}},
)
@requires(Permission.INCIDENT_WRITE)
def retry_job(job_id: JobId, service: Service) -> JobRead:
    """Queue a failed job again. It continues at the step that failed."""
    return JobRead.model_validate(service.retry(job_id))
