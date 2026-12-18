"""Database queries for log entries. No business rules, no commits."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy import ColumnElement, any_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.orm import Session

from app.models.log_entry import LogEntry, LogLevel
from app.models.log_file import LogFile


def _plain(value: Any) -> Any:
    """An enum member as its stored value (COPY doesn't go through SQLAlchemy's types)."""
    return value.value if isinstance(value, Enum) else value


def escape_like(text: str) -> str:
    """% and _ are wildcards in LIKE: escape them (and the escape character), so
    they match themselves."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True)
class EntryFilters:
    """Filters for browsing one file's entries. Empty fields mean "any"."""

    start: datetime | None = None  # timestamp >= start
    end: datetime | None = None  # timestamp <= end
    levels: tuple[LogLevel, ...] = field(default_factory=tuple)
    service: str | None = None  # exact match
    host: str | None = None  # exact match
    keyword: str | None = None  # in the message or stack trace, any case

    def conditions(self) -> list[ColumnElement[bool]]:
        found: list[ColumnElement[bool]] = []
        if self.start is not None:
            found.append(LogEntry.timestamp >= self.start)
        if self.end is not None:
            found.append(LogEntry.timestamp <= self.end)
        if self.levels:
            found.append(LogEntry.level.in_(self.levels))
        if self.service:
            found.append(LogEntry.service == self.service)
        if self.host:
            found.append(LogEntry.host == self.host)
        if self.keyword:
            pattern = f"%{escape_like(self.keyword)}%"
            found.append(
                or_(
                    LogEntry.message.ilike(pattern, escape="\\"),
                    LogEntry.stack_trace.ilike(pattern, escape="\\"),
                )
            )
        return found


class LogEntryRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_many(self, rows: Sequence[dict[str, Any]]) -> None:
        """Insert many entries at once with PostgreSQL's COPY (OPS-92).

        COPY streams the rows in one command. `execute(insert(LogEntry), rows)`
        sends one INSERT per row, and one huge INSERT ... VALUES spends its time
        in building the statement; for a 10,000-line file COPY is several times
        faster than either. It runs on the session's own connection, so it is
        part of the same transaction (and rolled back with it).

        Every row must have the same keys (to_row makes them so)."""
        if not rows:
            return
        columns = list(rows[0])
        convert = {"level": _plain, "attributes": Jsonb}
        raw_connection = self.session.connection().connection.driver_connection
        statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
            sql.Identifier(LogEntry.__tablename__),
            sql.SQL(", ").join(sql.Identifier(column) for column in columns),
        )
        with raw_connection.cursor() as cursor, cursor.copy(statement) as copy:
            for row in rows:
                copy.write_row([convert[c](row[c]) if c in convert else row[c] for c in columns])

    def delete_for_file(self, log_file_id: int) -> None:
        self.session.execute(delete(LogEntry).where(LogEntry.log_file_id == log_file_id))

    def list_for_file(self, log_file_id: int, limit: int = 1000, offset: int = 0) -> list[LogEntry]:
        query = (
            select(LogEntry)
            .where(LogEntry.log_file_id == log_file_id)
            .order_by(LogEntry.line_no)
            .limit(limit)
            .offset(offset)
        )
        return list(self.session.scalars(query))

    def search(
        self, log_file_id: int, filters: EntryFilters, limit: int, offset: int
    ) -> tuple[list[LogEntry], int]:
        """One page of a file's entries in line order, plus how many match in total."""
        where = [LogEntry.log_file_id == log_file_id, *filters.conditions()]
        total = self.session.scalar(select(func.count()).select_from(LogEntry).where(*where))
        query = (
            select(LogEntry).where(*where).order_by(LogEntry.line_no).limit(limit).offset(offset)
        )
        return list(self.session.scalars(query)), total or 0

    def keyword_matches(
        self, incident_id: int, keyword: str, levels: Sequence[LogLevel], limit: int
    ) -> list[LogEntry]:
        """Entries of any of the incident's files that contain `keyword` (any case),
        at one of these levels, earliest first. For the second pass (OPS-63)."""
        filters = EntryFilters(levels=tuple(levels), keyword=keyword)
        query = (
            select(LogEntry)
            .join(LogFile, LogFile.id == LogEntry.log_file_id)
            .where(LogFile.incident_id == incident_id, *filters.conditions())
            .order_by(LogEntry.timestamp.asc().nulls_last(), LogEntry.log_file_id, LogEntry.line_no)
            .limit(limit)
        )
        return list(self.session.scalars(query))

    def count_before(self, log_file_id: int, filters: EntryFilters, line_no: int) -> int:
        """How many matching entries come before this line (its position in the list)."""
        query = (
            select(func.count())
            .select_from(LogEntry)
            .where(
                LogEntry.log_file_id == log_file_id,
                LogEntry.line_no < line_no,
                *filters.conditions(),
            )
        )
        return self.session.scalar(query) or 0

    def distinct_values(self, incident_id: int, column: str, limit: int) -> list[str]:
        """The different services (or hosts) in an incident's logs, sorted."""
        values = getattr(LogEntry, column)
        query = (
            select(values)
            .join(LogFile, LogFile.id == LogEntry.log_file_id)
            .where(LogFile.incident_id == incident_id, values.is_not(None))
            .distinct()
            .order_by(values)
            .limit(limit)
        )
        return list(self.session.scalars(query))

    def messages_matching(self, incident_id: int, patterns: Sequence[str], limit: int) -> list[str]:
        """Messages of the incident's log entries that match any of the regular
        expressions (Postgres `~`), oldest first (OPS-81: CRM references)."""
        rows = self.session.scalars(
            select(LogEntry.message)
            .join(LogFile, LogFile.id == LogEntry.log_file_id)
            .where(LogFile.incident_id == incident_id)
            .where(or_(*(LogEntry.message.regexp_match(p) for p in patterns)))
            .order_by(LogEntry.timestamp, LogEntry.id)
            .limit(limit)
        )
        return list(rows)

    def get_many(self, entry_ids: Iterable[int]) -> dict[int, LogEntry]:
        ids = list(set(entry_ids))
        if not ids:
            return {}
        return {
            entry.id: entry
            for entry in self.session.scalars(select(LogEntry).where(LogEntry.id.in_(ids)))
        }

    def find_at_line(self, log_file_id: int, line_no: int) -> LogEntry | None:
        """The entry that covers this line (an entry can span several lines)."""
        query = select(LogEntry).where(
            LogEntry.log_file_id == log_file_id,
            LogEntry.line_no <= line_no,
            LogEntry.end_line_no >= line_no,
        )
        return self.session.scalars(query).first()

    def change_candidates(
        self,
        incident_id: int,
        keywords: Sequence[str],
        limit: int,
        near: datetime | None = None,
    ) -> list[LogEntry]:
        """Entries whose message contains one of the keywords (any level).

        Nearest `near` first (the incident start) when given, else oldest first.
        Entries without a timestamp come last."""
        order = (
            [func.abs(func.extract("epoch", LogEntry.timestamp - near)).asc().nulls_last()]
            if near is not None
            else []
        )
        query = (
            select(LogEntry)
            .join(LogFile, LogFile.id == LogEntry.log_file_id)
            .where(
                LogFile.incident_id == incident_id,
                # One lower() per row, then plain LIKEs (OPS-92): about 6x faster
                # than one ILIKE per keyword, which case-folds the message each time.
                # (Backslash is PostgreSQL's default LIKE escape; ESCAPE isn't
                # allowed with LIKE ANY.)
                func.lower(LogEntry.message).like(
                    any_(array([f"%{escape_like(word.lower())}%" for word in keywords]))
                ),
            )
            .order_by(*order, LogEntry.timestamp.asc().nulls_last(), LogEntry.id)
            .limit(limit)
        )
        return list(self.session.scalars(query))
