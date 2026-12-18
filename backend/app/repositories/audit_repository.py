"""Database queries for audit events. Insert and read only: there is
deliberately no update or delete (the table is append-only)."""

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.audit_event import AuditEvent

RELATED_BY_EVENT = (
    "timeline_marker",
    "investigation",
    "root_cause",
    "pending_action",
    "report_feedback",
    "validated_resolution",
)


class AuditRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, event: AuditEvent) -> AuditEvent:
        """Stage the event in the session. It's written on the caller's commit."""
        self.session.add(event)
        return event

    def list_for_entity(self, entity_type: str, entity_id: str) -> list[AuditEvent]:
        """The history of one record, oldest first."""
        statement = (
            select(AuditEvent)
            .where(AuditEvent.entity_type == entity_type, AuditEvent.entity_id == entity_id)
            # id breaks ties: events in one transaction share the same now().
            .order_by(AuditEvent.occurred_at, AuditEvent.id)
        )
        return list(self.session.scalars(statement))

    def list_for_incident(self, incident_id: int, log_file_ids: list[int]) -> list[AuditEvent]:
        """An incident's history together with its related records, oldest first:

        - the incident's own events
        - its log files' events (the caller passes their IDs; files are never deleted)
        - its timeline markers' events. A deleted marker is gone from its table,
          so these are found through the `incident_id` saved in the event
          itself: in `after` when the marker was created, in `before` when deleted.
        - the same way: its investigations, root causes and pending actions (P3).
        """
        marker_incident = func.coalesce(
            AuditEvent.after["incident_id"].astext, AuditEvent.before["incident_id"].astext
        )
        conditions = [
            and_(AuditEvent.entity_type == "incident", AuditEvent.entity_id == str(incident_id)),
            # Markers, investigations, root causes and actions keep the
            # incident's id in the event itself.
            and_(AuditEvent.entity_type.in_(RELATED_BY_EVENT), marker_incident == str(incident_id)),
        ]
        if log_file_ids:
            conditions.append(
                and_(
                    AuditEvent.entity_type == "log_file",
                    AuditEvent.entity_id.in_([str(file_id) for file_id in log_file_ids]),
                )
            )
        statement = (
            select(AuditEvent)
            .where(or_(*conditions))
            .order_by(AuditEvent.occurred_at, AuditEvent.id)
        )
        return list(self.session.scalars(statement))
