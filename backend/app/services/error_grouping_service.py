"""Recompute an incident's error groups from its log entries.

Called after every successful parse (so after each upload). The groups are
derived data: they're thrown away and recomputed in full each time, which is
simple and always consistent. The rules live in app/preprocessing/grouping.py.

Not recorded in the audit log: nothing is decided or changed by a person
here; the groups can always be recomputed from the log entries.
"""

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models.error_group import ErrorGroup
from app.models.incident import Incident
from app.preprocessing.grouping import IncidentWindow, group_entries
from app.repositories.error_group_repository import ErrorGroupRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.log_entry_repository import LogEntryRepository

MAX_GROUPS = 500  # keep the 500 most important groups of an incident


class ErrorGroupingService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.groups = ErrorGroupRepository(session)
        self.incidents = IncidentRepository(session)
        self.entries = LogEntryRepository(session)

    def list_for_incident(self, incident_id: int, limit: int = 50) -> list[ErrorGroup]:
        self._require_incident(incident_id)
        return self.groups.list_for_incident(incident_id, limit)

    def sample_evidence_ids(self, groups: list[ErrorGroup]) -> dict[int, list[str]]:
        """Group id -> EV-LOG IDs of its sample entries (so the UI can jump to them)."""
        entries = self.entries.get_many(i for g in groups for i in g.sample_entry_ids)
        return {
            group.id: [entries[i].evidence_id for i in group.sample_entry_ids if i in entries]
            for group in groups
        }

    def regroup(self, incident_id: int) -> list[ErrorGroup]:
        """Recompute the groups (adds them to the session; the caller commits)."""
        incident = self._require_incident(incident_id)
        window = IncidentWindow(start=incident.started_at, end=incident.resolved_at)
        logs_start, logs_end = self.groups.log_time_span(incident_id)
        ranked = group_entries(
            self.groups.error_candidates(incident_id), window, logs_start, logs_end
        )
        rows = [
            ErrorGroup(
                incident_id=incident_id,
                fingerprint=group.fingerprint,
                rank=rank,
                template=group.template,
                service=group.service,
                level=group.level,
                count=group.count,
                first_seen=group.first_seen,
                last_seen=group.last_seen,
                sample_entry_ids=group.sample_entry_ids,
                last_entry_id=group.last_entry_id,
                count_before=group.count_before,
                count_during=group.count_during,
                is_spike=group.is_spike,
            )
            for rank, group in enumerate(ranked[:MAX_GROUPS], 1)
        ]
        self.groups.replace_for_incident(incident_id, rows)
        return rows

    def _require_incident(self, incident_id: int) -> Incident:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        return incident
