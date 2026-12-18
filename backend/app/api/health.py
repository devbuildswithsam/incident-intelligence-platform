"""Health check route: a cheap way to ask "is the backend running?".

Used by the frontend status page, Docker Compose and CI.
The route only handles HTTP; the actual check lives in services/.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import __version__
from app.api.security import public
from app.services.health_service import DatabaseStatus, get_database_status

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    # "ok": everything works. "degraded": the API runs, but a dependency
    # (the database) is down. Always HTTP 200, because the API itself answered.
    status: Literal["ok", "degraded"]
    version: str
    database: DatabaseStatus


@router.get("/health", response_model=HealthResponse)
@public
def health(
    # Depends(): FastAPI calls get_database_status() for each request and passes
    # the result in. Tests can swap that function out (dependency override).
    database: Annotated[DatabaseStatus, Depends(get_database_status)],
) -> HealthResponse:
    return HealthResponse(
        status="ok" if database == "ok" else "degraded",
        version=__version__,
        database=database,
    )
