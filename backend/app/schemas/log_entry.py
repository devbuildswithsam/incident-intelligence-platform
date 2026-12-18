"""API shapes for browsing log entries in the UI."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.log_entry import LogLevel


class LogEntryRead(BaseModel):
    """One parsed log entry, as shown in the log viewer.

    `raw` is left out: the viewer shows the message and stack trace, and the
    whole original file can still be downloaded.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    log_file_id: int
    evidence_id: str  # EV-LOG-<file>:<line>
    line_no: int
    end_line_no: int
    timestamp: datetime | None
    level: LogLevel | None
    service: str | None
    host: str | None
    logger: str | None
    message: str
    trace_id: str | None
    request_id: str | None
    transaction_id: str | None
    stack_trace: str | None
    attributes: dict[str, Any]


class LogEntryPage(BaseModel):
    items: list[LogEntryRead]
    total: int  # entries matching the filters, on all pages
    offset: int
    limit: int
    # With `at_line`: the first line of the entry covering that line, if it
    # matches the filters (the UI highlights it). Otherwise null.
    target_line_no: int | None = None


class LogFacets(BaseModel):
    """Values to offer in the filters, from all of the incident's log files."""

    services: list[str]
    hosts: list[str]
    first_timestamp: datetime | None
    last_timestamp: datetime | None
