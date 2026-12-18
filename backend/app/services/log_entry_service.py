"""Browsing an incident's log entries: filtered pages and filter values.

Read-only, so nothing here is audited. The log viewer in the UI uses it.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, RequestRejected
from app.models.log_entry import LogEntry
from app.repositories.error_group_repository import ErrorGroupRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.log_entry_repository import EntryFilters, LogEntryRepository
from app.repositories.log_file_repository import LogFileRepository

MAX_FACET_VALUES = 200  # services or hosts offered in a filter


@dataclass
class EntryPage:
    items: list[LogEntry]
    total: int
    offset: int
    limit: int
    target_line_no: int | None = None


@dataclass
class Facets:
    services: list[str]
    hosts: list[str]
    first_timestamp: datetime | None
    last_timestamp: datetime | None


class LogEntryService:
    def __init__(self, session: Session) -> None:
        self.incidents = IncidentRepository(session)
        self.files = LogFileRepository(session)
        self.entries = LogEntryRepository(session)
        self.groups = ErrorGroupRepository(session)

    def browse(
        self,
        incident_id: int,
        log_file_id: int,
        filters: EntryFilters,
        limit: int,
        offset: int = 0,
        at_line: int | None = None,
    ) -> EntryPage:
        """One page of a file's entries, in line order.

        With `at_line`, `offset` is ignored: the page returned is the one that
        contains the entry covering that line. That's how an evidence link
        (EV-LOG-12:47) opens at the right place.
        """
        log_file = self.files.get(log_file_id)
        if log_file is None or log_file.incident_id != incident_id:
            raise NotFoundError("Log file", log_file_id)
        if filters.start and filters.end and filters.start > filters.end:
            raise RequestRejected(422, "The start of the time range is after its end.")

        target = self.entries.find_at_line(log_file_id, at_line) if at_line else None
        if target is not None:
            position = self.entries.count_before(log_file_id, filters, target.line_no)
            offset = position - position % limit  # start of the page it is on

        items, total = self.entries.search(log_file_id, filters, limit, offset)
        # Only report the target if it passed the filters (so it's on this page).
        found = target is not None and any(item.id == target.id for item in items)
        return EntryPage(
            items, total, offset, limit, target_line_no=target.line_no if found else None
        )

    def facets(self, incident_id: int) -> Facets:
        if self.incidents.get(incident_id) is None:
            raise NotFoundError("Incident", incident_id)
        first, last = self.groups.log_time_span(incident_id)
        return Facets(
            services=self.entries.distinct_values(incident_id, "service", MAX_FACET_VALUES),
            hosts=self.entries.distinct_values(incident_id, "host", MAX_FACET_VALUES),
            first_timestamp=first,
            last_timestamp=last,
        )
