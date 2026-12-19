"""Log file routes: upload, list and download an incident's log files, and
browse their parsed entries (with filters) in the log viewer.

All checks live in LogFileService. The upload route reads the multipart form
itself (instead of taking an `UploadFile` parameter), so it can refuse an
oversized request from its Content-Length header *before* reading the body.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.api.incidents import IncidentId
from app.api.security import requires
from app.core.config import get_settings
from app.core.errors import RequestRejected
from app.core.permissions import Permission
from app.db.session import get_db
from app.models.log_entry import LogLevel
from app.repositories.log_entry_repository import EntryFilters
from app.schemas.log_entry import LogEntryPage, LogEntryRead, LogFacets
from app.schemas.log_file import LogFileRead
from app.services.log_entry_service import LogEntryService
from app.services.log_file_service import LogFileService

router = APIRouter(prefix="/incidents/{incident_id}/logs", tags=["logs"])

# Room for the multipart wrapping around the file (boundaries, part headers).
MULTIPART_OVERHEAD = 64 * 1024


def get_log_file_service(db: Annotated[Session, Depends(get_db)]) -> LogFileService:
    settings = get_settings()
    return LogFileService(db, settings.upload_dir, settings.log_upload_max_bytes)


def get_log_entry_service(db: Annotated[Session, Depends(get_db)]) -> LogEntryService:
    return LogEntryService(db)


Service = Annotated[LogFileService, Depends(get_log_file_service)]
EntryService = Annotated[LogEntryService, Depends(get_log_entry_service)]
LogFileId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Log file id")]

# Describes the form in the API docs, so /docs shows a file picker.
UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}
UPLOAD_ERRORS: dict[int | str, dict[str, str]] = {
    404: {"description": "Incident not found"},
    409: {"description": "The same file is already uploaded to this incident"},
    413: {"description": "File larger than LOG_UPLOAD_MAX_BYTES"},
    415: {"description": "Extension is not .log, .txt, .json or .jsonl"},
    422: {"description": "Empty, binary or not UTF-8 text, or no 'file' field"},
}
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Not found"}}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=LogFileRead,
    openapi_extra=UPLOAD_BODY,
    responses=UPLOAD_ERRORS,
)
@requires(Permission.INCIDENT_WRITE)
async def upload_log_file(
    incident_id: IncidentId, request: Request, service: Service
) -> LogFileRead:
    """Upload one log file (form field `file`) to an incident."""
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > service.max_bytes + MULTIPART_OVERHEAD:
        raise service.too_large()

    async with request.form(max_files=1, max_fields=1) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise RequestRejected(422, "Send the log file in a multipart form field named 'file'.")
        # The service is synchronous (database, disk), so it runs in a worker
        # thread instead of blocking the server's event loop.
        return await run_in_threadpool(
            lambda: LogFileRead.model_validate(
                service.upload(incident_id, upload.filename, upload.file)
            )
        )


@router.get("", response_model=list[LogFileRead], responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def list_log_files(incident_id: IncidentId, service: Service) -> list[LogFileRead]:
    """The incident's log files, oldest upload first."""
    return [LogFileRead.model_validate(f) for f in service.list_for_incident(incident_id)]


@router.get(
    "/{log_file_id}/download",
    response_class=FileResponse,
    responses={200: {"content": {"text/plain": {}}}, **NOT_FOUND},
)
@requires(Permission.INCIDENT_READ)
def download_log_file(
    incident_id: IncidentId, log_file_id: LogFileId, service: Service
) -> FileResponse:
    """The file exactly as uploaded, as a download (never shown inline)."""
    log_file = service.get(incident_id, log_file_id)
    return FileResponse(
        service.path_of(log_file),
        media_type=log_file.content_type,
        filename=log_file.original_name,
        content_disposition_type="attachment",
        # Browsers must not guess another type (such as HTML) from the content.
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/facets", responses=NOT_FOUND)
@requires(Permission.INCIDENT_READ)
def get_log_facets(incident_id: IncidentId, service: EntryService) -> LogFacets:
    """Services, hosts and the time span of the incident's logs (for the filters)."""
    found = service.facets(incident_id)
    return LogFacets(
        services=found.services,
        hosts=found.hosts,
        first_timestamp=found.first_timestamp,
        last_timestamp=found.last_timestamp,
    )


def _as_utc(value: datetime | None) -> datetime | None:
    """A time without a time zone is read as UTC (log timestamps are stored in UTC)."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


@router.get(
    "/{log_file_id}/entries",
    responses={**NOT_FOUND, 422: {"description": "Invalid filter (e.g. from after to)"}},
)
@requires(Permission.INCIDENT_READ)
def list_log_entries(
    incident_id: IncidentId,
    log_file_id: LogFileId,
    service: EntryService,
    start: Annotated[datetime | None, Query(alias="from", description="Earliest time")] = None,
    end: Annotated[datetime | None, Query(alias="to", description="Latest time")] = None,
    level: Annotated[list[LogLevel] | None, Query(description="Repeat for several")] = None,
    service_name: Annotated[str | None, Query(alias="service", max_length=200)] = None,
    host: Annotated[str | None, Query(max_length=200)] = None,
    q: Annotated[str | None, Query(max_length=200, description="Keyword, any case")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    at_line: Annotated[
        int | None,
        Query(ge=1, le=2_147_483_647, description="Return the page with this line"),
    ] = None,
) -> LogEntryPage:
    """One page of a file's parsed entries, in line order, with optional filters.

    Times with a time zone (2026-03-14T09:00:00Z) are best; without one, UTC
    is assumed. Entries without a timestamp are left out when a time filter is set.
    """
    filters = EntryFilters(
        start=_as_utc(start),
        end=_as_utc(end),
        levels=tuple(level or ()),
        service=service_name or None,
        host=host or None,
        keyword=(q or "").strip() or None,
    )
    page = service.browse(incident_id, log_file_id, filters, limit, offset, at_line)
    return LogEntryPage(
        items=[LogEntryRead.model_validate(entry) for entry in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
        target_line_no=page.target_line_no,
    )
