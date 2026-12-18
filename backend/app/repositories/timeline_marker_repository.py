"""Database queries for timeline markers. No business rules, no commits."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.timeline_marker import TimelineMarker


class TimelineMarkerRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, marker_id: int) -> TimelineMarker | None:
        return self.session.get(TimelineMarker, marker_id)

    def add(self, marker: TimelineMarker) -> TimelineMarker:
        self.session.add(marker)
        return marker

    def delete(self, marker: TimelineMarker) -> None:
        self.session.delete(marker)

    def list_for_incident(self, incident_id: int) -> list[TimelineMarker]:
        """An incident's markers in time order (then in the order they were added)."""
        query = (
            select(TimelineMarker)
            .where(TimelineMarker.incident_id == incident_id)
            .order_by(TimelineMarker.time, TimelineMarker.id)
        )
        return list(self.session.scalars(query))
