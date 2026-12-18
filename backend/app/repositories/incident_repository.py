"""Database queries for incidents. No business rules, no commits."""

from collections.abc import Iterable

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.orm import Session

from app.models.incident import Incident, IncidentStatus
from app.schemas.incident import IncidentListParams

# Allowed sort names -> columns. The API only accepts these names (see
# IncidentSort), so text from the URL is never put into SQL directly.
SORT_COLUMNS = {
    "created_at": Incident.created_at,
    "updated_at": Incident.updated_at,
    "started_at": Incident.started_at,
    "priority": Incident.priority,  # P1 < P2 < P3 < P4, as text too
    "status": Incident.status,
    "title": Incident.title,
}


def _escape_like(text: str) -> str:
    r"""Make % and _ in search text match literally ("50%" finds "50%", not "50 anything").

    In SQL LIKE, % means "any text" and _ means "any one character".
    The backslash (the escape character below) is escaped first.
    """
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class IncidentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, incident_id: int) -> Incident | None:
        return self.session.get(Incident, incident_id)

    def get_by_ref(self, external_ref: str) -> Incident | None:
        return self.session.scalars(
            select(Incident).where(Incident.external_ref == external_ref)
        ).first()

    def get_many(self, incident_ids: Iterable[int]) -> dict[int, Incident]:
        ids = list(incident_ids)
        if not ids:
            return {}
        rows = self.session.scalars(select(Incident).where(Incident.id.in_(ids)))
        return {incident.id: incident for incident in rows}

    def all_ids(self) -> list[int]:
        return list(self.session.scalars(select(Incident.id).order_by(Incident.id)))

    def find_open_trigger(self, source: str, key: str) -> Incident | None:
        """The open (not Resolved or Closed) incident an alert opened (OPS-80)."""
        return self.session.scalars(
            select(Incident).where(
                Incident.trigger_source == source,
                Incident.trigger_key == key,
                Incident.status.not_in([IncidentStatus.RESOLVED, IncidentStatus.CLOSED]),
            )
        ).first()

    def add(self, incident: Incident) -> Incident:
        self.session.add(incident)
        return incident

    def search(self, params: IncidentListParams) -> tuple[list[Incident], int]:
        """One page of incidents matching the filters, plus the total count."""
        filters = self._filters(params)

        total = self.session.scalar(select(func.count()).select_from(Incident).where(*filters))

        statement: Select[tuple[Incident]] = select(Incident).where(*filters)
        statement = self._order(statement, params.sort)
        statement = statement.limit(params.page_size).offset((params.page - 1) * params.page_size)

        return list(self.session.scalars(statement)), total or 0

    @staticmethod
    def _filters(params: IncidentListParams) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = []
        if params.q:
            # ILIKE = case-insensitive LIKE. Bound parameters keep this safe
            # from SQL injection; _escape_like handles the wildcards.
            pattern = f"%{_escape_like(params.q)}%"
            filters.append(
                or_(
                    Incident.title.ilike(pattern, escape="\\"),
                    Incident.description.ilike(pattern, escape="\\"),
                    Incident.external_ref.ilike(pattern, escape="\\"),
                )
            )
        # A repeated filter means "any of these values" (SQL: IN (...)).
        if params.status:
            filters.append(Incident.status.in_(params.status))
        if params.priority:
            filters.append(Incident.priority.in_(params.priority))
        if params.category:
            filters.append(Incident.category.in_(params.category))
        if params.environment:
            filters.append(Incident.environment.in_(params.environment))
        return filters

    @staticmethod
    def _order(statement: Select[tuple[Incident]], sort: str) -> Select[tuple[Incident]]:
        descending = sort.startswith("-")
        column = SORT_COLUMNS[sort.removeprefix("-")]
        primary = column.desc() if descending else column.asc()
        # Incidents without a start time go last either way.
        primary = primary.nulls_last()
        # id as a tie-breaker gives a stable order, so paging never shows an
        # incident twice or skips one when several share the same value.
        tie_breaker = Incident.id.desc() if descending else Incident.id.asc()
        return statement.order_by(primary, tie_breaker)
