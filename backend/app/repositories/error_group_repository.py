"""Database queries for error groups. No business rules, no commits."""

from collections.abc import Iterator, Sequence
from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.models.error_group import ErrorGroup
from app.models.log_entry import LogEntry
from app.models.log_file import LogFile
from app.preprocessing.grouping import GROUPED_LEVELS, EntryInfo


class ErrorGroupRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_incident(self, incident_id: int, limit: int) -> list[ErrorGroup]:
        query = (
            select(ErrorGroup)
            .where(ErrorGroup.incident_id == incident_id)
            .order_by(ErrorGroup.rank)
            .limit(limit)
        )
        return list(self.session.scalars(query))

    def get_by_fingerprint(self, incident_id: int, fingerprint: str) -> ErrorGroup | None:
        query = select(ErrorGroup).where(
            ErrorGroup.incident_id == incident_id, ErrorGroup.fingerprint == fingerprint
        )
        return self.session.scalars(query).first()

    def replace_for_incident(self, incident_id: int, groups: Sequence[ErrorGroup]) -> None:
        self.session.execute(delete(ErrorGroup).where(ErrorGroup.incident_id == incident_id))
        self.session.add_all(groups)

    def log_time_span(self, incident_id: int) -> tuple[datetime | None, datetime | None]:
        """Earliest and latest timestamp of all the incident's log entries."""
        query = (
            select(func.min(LogEntry.timestamp), func.max(LogEntry.timestamp))
            .join(LogFile, LogFile.id == LogEntry.log_file_id)
            .where(LogFile.incident_id == incident_id)
        )
        earliest, latest = self.session.execute(query).one()
        return earliest, latest

    def error_candidates(self, incident_id: int) -> Iterator[EntryInfo]:
        """Entries that may be errors: WARN and above, or without a level.

        (The grouping rules make the final decision for entries without a
        level.) Read in batches, so a big incident isn't loaded all at once.
        """
        query = (
            select(
                LogEntry.id, LogEntry.message, LogEntry.level, LogEntry.service, LogEntry.timestamp
            )
            .join(LogFile, LogFile.id == LogEntry.log_file_id)
            .where(
                LogFile.incident_id == incident_id,
                or_(LogEntry.level.in_(sorted(GROUPED_LEVELS)), LogEntry.level.is_(None)),
            )
            .order_by(LogEntry.log_file_id, LogEntry.line_no)
            .execution_options(yield_per=5000)
        )
        for row in self.session.execute(query):
            level = row.level.value if row.level is not None else None
            yield EntryInfo(row.id, row.message, level, row.service, row.timestamp)
