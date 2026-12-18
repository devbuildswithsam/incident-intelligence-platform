"""Timeline markers: add, list and delete an incident's markers, with audit events.

Each change is one unit of work: the marker and its audit event are saved
together, or neither is. There is no "edit": to fix a typo, delete the marker
and add it again (both steps are in the audit log with all their values).
"""

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models.timeline_marker import TimelineMarker
from app.repositories.incident_repository import IncidentRepository
from app.repositories.timeline_marker_repository import TimelineMarkerRepository
from app.schemas.timeline_marker import MarkerCreate
from app.services.audit_service import AuditService, snapshot

ENTITY = "timeline_marker"


class TimelineMarkerService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.incidents = IncidentRepository(session)
        self.markers = TimelineMarkerRepository(session)
        self.audit = audit or AuditService(session)

    def list_for_incident(self, incident_id: int) -> list[TimelineMarker]:
        self._require_incident(incident_id)
        return self.markers.list_for_incident(incident_id)

    def create(self, incident_id: int, data: MarkerCreate) -> TimelineMarker:
        self._require_incident(incident_id)
        marker = self.markers.add(
            TimelineMarker(
                incident_id=incident_id,
                **data.model_dump(),
                # Until users log in, the configured default actor added it.
                created_by=self.audit.actor,
            )
        )
        self.session.flush()  # assigns id and created_at
        self.audit.record(
            action="timeline_marker.created",
            entity_type=ENTITY,
            entity_id=marker.id,
            after=snapshot(marker),  # includes incident_id
        )
        self.session.commit()
        return marker

    def delete(self, incident_id: int, marker_id: int) -> None:
        marker = self.markers.get(marker_id)
        # Another incident's marker is "not found" here.
        if marker is None or marker.incident_id != incident_id:
            raise NotFoundError("Timeline marker", marker_id)
        before = snapshot(marker)
        self.markers.delete(marker)
        self.audit.record(
            action="timeline_marker.deleted",
            entity_type=ENTITY,
            entity_id=marker_id,
            before=before,  # everything it said, so the audit log keeps it
        )
        self.session.commit()

    def _require_incident(self, incident_id: int) -> None:
        if self.incidents.get(incident_id) is None:
            raise NotFoundError("Incident", incident_id)
