"""Incident business rules: create, update, status changes, and their audit trail.

Each public method is one unit of work: it changes data, records the audit
event in the same session, and commits once. So the change and its audit
event are saved together, or neither is (see ADR 0004).
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, RuleViolation
from app.models.audit_event import AuditEvent
from app.models.incident import Incident, IncidentStatus
from app.repositories.audit_repository import AuditRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.log_file_repository import LogFileRepository
from app.schemas.incident import IncidentCreate, IncidentListParams, IncidentUpdate
from app.services.audit_service import AuditService, snapshot
from app.services.error_grouping_service import ErrorGroupingService
from app.services.incident_index_service import IncidentIndexService

ENTITY = "incident"

# Statuses that mean "the problem is fixed".
DONE_STATUSES = frozenset({IncidentStatus.RESOLVED, IncidentStatus.CLOSED})

# The incident window (start to resolve) decides which errors are "during" the
# incident, so changing either time means the error groups must be recomputed.
WINDOW_FIELDS = ("started_at", "resolved_at")

# The fields in an incident's similar-incidents profile (OPS-41): changing one
# re-embeds it (as does a new window, which regroups the errors).
PROFILE_FIELDS = ("title", "description", "affected_system", "category")


def _now() -> datetime:
    return datetime.now(UTC)


def _check_time_order(times: dict[str, datetime | None]) -> None:
    """Detected and resolved can't be before started (using the final values)."""
    started = times["started_at"]
    if started is None:
        return
    for field in ("detected_at", "resolved_at"):
        value = times[field]
        if value is not None and value < started:
            raise RuleViolation(field, f"{field} cannot be before started_at", value)


class IncidentService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.incidents = IncidentRepository(session)
        self.audit = audit or AuditService(session)

    # --- Reading -------------------------------------------------------------

    def get(self, incident_id: int) -> Incident:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        return incident

    def search(self, params: IncidentListParams) -> tuple[list[Incident], int]:
        return self.incidents.search(params)

    def history(self, incident_id: int) -> list[AuditEvent]:
        """The incident's own changes plus its log files' and markers' events
        (uploads, parse results, markers added or deleted), oldest first."""
        self.get(incident_id)  # 404 for an unknown incident, not an empty list
        files = LogFileRepository(self.session).list_for_incident(incident_id)
        return AuditRepository(self.session).list_for_incident(incident_id, [f.id for f in files])

    # --- Writing -------------------------------------------------------------

    def create(self, data: IncidentCreate) -> Incident:
        incident = self.incidents.add(Incident(**data.model_dump()))
        self.session.flush()  # the database assigns id, external_ref, defaults

        self.audit.record_created(ENTITY, incident.id, snapshot(incident))
        self.session.commit()
        IncidentIndexService(self.session).queue_embed(incident.id)
        return incident

    def update(self, incident_id: int, data: IncidentUpdate) -> Incident:
        incident = self.get(incident_id)
        # Only the fields the client actually sent.
        changes: dict[str, Any] = data.model_dump(exclude_unset=True)
        self._apply_status_rules(incident, changes)

        # Check the times as they *will be*, mixing sent and stored values.
        _check_time_order(
            {
                field: changes.get(field, getattr(incident, field))
                for field in ("started_at", "detected_at", "resolved_at")
            }
        )

        before = snapshot(incident)
        for field, value in changes.items():
            setattr(incident, field, value)
        self.session.flush()

        # Same transaction as the update: the new times and the groups that
        # match them are saved together (or not at all).
        # (Snapshots hold JSON text, so compare snapshot with snapshot.)
        after = snapshot(incident)
        window_changed = any(after[field] != before[field] for field in WINDOW_FIELDS)
        if window_changed:
            ErrorGroupingService(self.session).regroup(incident.id)

        status_changed = incident.status != before["status"]
        self.audit.record_changes(
            ENTITY,
            incident.id,
            before,
            after,
            action="incident.status_changed" if status_changed else "incident.updated",
        )
        self.session.commit()
        if window_changed or any(after[field] != before[field] for field in PROFILE_FIELDS):
            IncidentIndexService(self.session).queue_embed(incident.id)
        return incident

    @staticmethod
    def _apply_status_rules(incident: Incident, changes: dict[str, Any]) -> None:
        """Keep resolved_at in step with status. A resolved_at the client sends wins.

        - Resolved / Closed: resolved_at becomes "now", unless it's already set.
        - Reopened (back to New, In Progress or On Hold): resolved_at is cleared.
        """
        new_status = changes.get("status")
        if new_status is None or new_status == incident.status or "resolved_at" in changes:
            return
        if new_status in DONE_STATUSES:
            if incident.resolved_at is None:
                changes["resolved_at"] = _now()
        elif incident.resolved_at is not None:
            changes["resolved_at"] = None
