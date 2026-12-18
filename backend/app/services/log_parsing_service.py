"""Parse a stored log file into normalised `log_entries` rows.

Runs right after an upload (synchronously for now; in P3 it moves to a
background job, which is why it's its own service).

    1. read the first 50 lines and pick a parser (jsonl, syslog, text or raw)
    2. parse the whole file, inserting entries 1,000 at a time
    3. mark the file "parsed", with its format and entry count
    4. recompute the incident's error groups (ErrorGroupingService)
    5. queue the incident's re-embedding for similar-incidents search (OPS-41)

If anything goes wrong, the entries inserted so far are rolled back and the
file is marked "failed" with the reason. The uploaded file itself is kept, so
it can be downloaded, and parsed again once the problem is fixed.
"""

import math
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.models.log_file import LogFile, LogFileStatus
from app.preprocessing.parsers import LogParser, ParsedEntry, detect_parser
from app.repositories.log_entry_repository import LogEntryRepository
from app.services.audit_service import AuditService
from app.services.error_grouping_service import ErrorGroupingService
from app.services.incident_index_service import IncidentIndexService

ENTITY = "log_file"
BATCH_SIZE = 1000
MAX_ERROR_LENGTH = 1000

# Column -> its maximum length, so an overly long value is cut, not rejected.
MAX_LENGTHS = {
    "service": 200,
    "host": 200,
    "logger": 300,
    "trace_id": 100,
    "request_id": 100,
    "transaction_id": 100,
}


# Very long text is cut (OPS-89): a 20 MB "line" would otherwise be stored,
# shown and processed whole. The cut is at a space, so no half value (half a
# card number) is left for redaction to miss; the rest is dropped, not stored.
MAX_TEXT_LENGTHS = {"message": 8_000, "stack_trace": 32_000, "raw": 40_000}
CUT_MARK = " … [cut: {count} more characters]"


def _clip(value: str | None, limit: int) -> str | None:
    return value[:limit] if value is not None else None


def clip_text(value: str | None, limit: int) -> str | None:
    """`value` within `limit` characters, cut at a space, with a note of what's missing."""
    if value is None or len(value) <= limit:
        return value
    head = value[:limit]
    space = max(head.rfind(" "), head.rfind("\n"), head.rfind("\t"))
    head = head[:space] if space > 0 else ""
    return head + CUT_MARK.format(count=len(value) - len(head))


def _storable(value: Any) -> Any:
    """Make parsed values safe for PostgreSQL.

    PostgreSQL text can't contain NUL characters, and its JSON type has no
    NaN or Infinity. A JSON log line can produce both ("\\u0000", NaN), so
    NULs are removed and NaN/Infinity become text.
    """
    # Fast paths for the common exact types (called for every value of every
    # entry, OPS-92); subclasses such as LogLevel fall through to the checks below.
    kind = type(value)
    if kind is str:
        return value.replace("\x00", "") if "\x00" in value else value
    if kind is int or kind is bool or value is None:
        return value
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {_storable(str(key)): _storable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_storable(item) for item in value]
    return value


def to_row(log_file_id: int, entry: ParsedEntry) -> dict[str, Any]:
    """A parsed entry as a `log_entries` row."""
    row: dict[str, Any] = {
        "log_file_id": log_file_id,
        "line_no": entry.line_no,
        "end_line_no": entry.end_line_no,
        "timestamp": entry.timestamp,
        "level": entry.level,
        "message": entry.message,
        "stack_trace": entry.stack_trace,
        "attributes": entry.attributes,
        "raw": entry.raw,
    }
    for column, limit in MAX_LENGTHS.items():
        row[column] = _clip(getattr(entry, column), limit)
    for column, limit in MAX_TEXT_LENGTHS.items():
        row[column] = clip_text(row[column], limit)
    return _storable(row)


def _batches(rows: Iterator[dict[str, Any]], size: int) -> Iterator[list[dict[str, Any]]]:
    while batch := list(islice(rows, size)):
        yield batch


class LogParsingService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.entries = LogEntryRepository(session)
        self.audit = audit or AuditService(session)

    def parse(self, log_file: LogFile, path: Path) -> LogFile:
        """Parse `path` (the stored copy of `log_file`) and commit the result.

        Never raises for a bad file: the outcome is in `log_file.status`.
        """
        log_file_id = log_file.id
        try:
            parser = self._detect(path)
            count = self._store_entries(log_file_id, parser, path)
            log_file.status = LogFileStatus.PARSED
            log_file.format = parser.name
            log_file.entry_count = count
            log_file.parse_error = None
            # The new entries change the incident's error groups.
            ErrorGroupingService(self.session).regroup(log_file.incident_id)
            action = "log_file.parsed"
        except Exception as error:  # any problem: keep the file, record the failure
            self.session.rollback()  # drops the half-inserted entries
            log_file.status = LogFileStatus.FAILED
            log_file.format = None
            log_file.entry_count = None
            log_file.parse_error = f"{type(error).__name__}: {error}"[:MAX_ERROR_LENGTH]
            action = "log_file.parse_failed"

        # The audit event says what happened, never the file's content (an
        # error message could quote a log line, so it's not included).
        self.audit.record(
            action=action,
            entity_type=ENTITY,
            entity_id=log_file_id,
            after={
                "status": log_file.status.value,
                "format": log_file.format,
                "entry_count": log_file.entry_count,
            },
        )
        self.session.commit()
        if log_file.status == LogFileStatus.PARSED:
            # New error groups change the similar-incidents profile (OPS-41).
            IncidentIndexService(self.session).queue_embed(log_file.incident_id)
        return log_file

    # --- Internals ---------------------------------------------------------------

    @staticmethod
    def _detect(path: Path) -> LogParser:
        # utf-8-sig also accepts files that start with a byte-order mark.
        with path.open(encoding="utf-8-sig") as lines:
            return detect_parser(lines)

    def _store_entries(self, log_file_id: int, parser: LogParser, path: Path) -> int:
        self.entries.delete_for_file(log_file_id)  # parsing again replaces old entries
        count = 0
        with path.open(encoding="utf-8-sig") as lines:
            rows = (to_row(log_file_id, entry) for entry in parser.parse(lines))
            for batch in _batches(rows, BATCH_SIZE):
                self.entries.add_many(batch)
                count += len(batch)
        return count
