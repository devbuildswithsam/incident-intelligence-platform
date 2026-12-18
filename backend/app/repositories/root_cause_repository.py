"""Database queries for root causes. No commits."""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.root_cause import RootCause, RootCauseStatus


class RootCauseRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, root_cause_id: int) -> RootCause | None:
        return self.session.get(RootCause, root_cause_id)

    def add(self, cause: RootCause) -> RootCause:
        self.session.add(cause)
        return cause

    def list_for_incident(self, incident_id: int) -> list[RootCause]:
        """Oldest first."""
        query = select(RootCause).where(RootCause.incident_id == incident_id).order_by(RootCause.id)
        return list(self.session.scalars(query))

    def latest_confirmed(self, incident_ids: Iterable[int]) -> dict[int, RootCause]:
        """Incident id -> its most recently confirmed root cause (if any)."""
        ids = list(incident_ids)
        if not ids:
            return {}
        query = (
            select(RootCause)
            .where(RootCause.incident_id.in_(ids), RootCause.status == RootCauseStatus.CONFIRMED)
            .order_by(RootCause.status_changed_at.asc().nulls_first(), RootCause.id)
        )
        # Later rows overwrite earlier ones: the last confirmed wins.
        return {cause.incident_id: cause for cause in self.session.scalars(query)}

    def list_for_investigation(self, investigation_id: int) -> list[RootCause]:
        query = (
            select(RootCause)
            .where(RootCause.investigation_id == investigation_id)
            .order_by(RootCause.report_index, RootCause.id)
        )
        return list(self.session.scalars(query))
