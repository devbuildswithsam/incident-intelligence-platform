"""Root causes and their human-controlled status (OPS-30).

Two ways in, on purpose very different:

- `create_from_report` is what the investigation job calls. It takes no
  status at all: AI causes are always created as SUSPECTED. `_add` refuses an
  AI cause with any other status, as a second lock on the same door.
- `change_status` is what the engineer API calls. It is the only code that
  changes a status. It checks the transition, requires a note for Confirmed
  and Rejected, and records the change in the audit log.

There is no other code path that writes `status`.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, RequestRejected, RuleViolation
from app.core.permissions import Permission
from app.models.root_cause import RootCause, RootCauseSource, RootCauseStatus
from app.repositories.incident_repository import IncidentRepository
from app.repositories.root_cause_repository import RootCauseRepository
from app.services.audit_service import AuditService, snapshot
from app.services.authorization import authorize
from app.services.incident_index_service import IncidentIndexService

ENTITY = "root_cause"
AI_ACTOR = "incident-intelligence-ai"  # the audit actor for causes the AI proposes

S = RootCauseStatus
ALLOWED: dict[RootCauseStatus, frozenset[RootCauseStatus]] = {
    S.SUSPECTED: frozenset({S.UNDER_INVESTIGATION, S.CONFIRMED, S.REJECTED}),
    S.UNDER_INVESTIGATION: frozenset({S.SUSPECTED, S.CONFIRMED, S.REJECTED}),
    S.CONFIRMED: frozenset({S.UNDER_INVESTIGATION}),  # reopen
    S.REJECTED: frozenset({S.UNDER_INVESTIGATION}),  # reopen
}
NOTE_REQUIRED = frozenset({S.CONFIRMED, S.REJECTED})


class AiStatusRefused(ValueError):
    """Something tried to create an AI root cause with a status other than Suspected."""


class RootCauseService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.incidents = IncidentRepository(session)
        self.causes = RootCauseRepository(session)
        self.audit = audit or AuditService(session)

    # --- reading --------------------------------------------------------------

    def get(self, root_cause_id: int) -> RootCause:
        cause = self.causes.get(root_cause_id)
        if cause is None:
            raise NotFoundError("Root cause", root_cause_id)
        return cause

    def list_for_incident(self, incident_id: int) -> list[RootCause]:
        if self.incidents.get(incident_id) is None:
            raise NotFoundError("Incident", incident_id)
        return self.causes.list_for_incident(incident_id)

    # --- the AI's way in: always Suspected -----------------------------------------

    def create_from_report(
        self,
        incident_id: int,
        investigation_id: int,
        suspected_causes: list[dict[str, Any]],
        unsupported_indexes: set[int],
    ) -> list[RootCause]:
        """One SUSPECTED root cause per suspected cause of a validated report.

        Adds them to the session (the caller commits). Running it again for
        the same investigation adds nothing (a retried job).
        """
        if self.causes.list_for_investigation(investigation_id):
            return []
        ai_audit = AuditService(self.session, actor=AI_ACTOR)
        created = []
        for index, item in enumerate(suspected_causes):
            cause = self._add(
                RootCause(
                    incident_id=incident_id,
                    investigation_id=investigation_id,
                    report_index=index,
                    title=item["title"],
                    description=item["explanation"],
                    confidence=item.get("confidence"),
                    evidence_ids=list(item.get("evidence_ids", [])),
                    unsupported=index in unsupported_indexes,
                    source=RootCauseSource.AI,
                    status=RootCauseStatus.SUSPECTED,
                    created_by=AI_ACTOR,
                )
            )
            ai_audit.record_created(ENTITY, cause.id, snapshot(cause))
            created.append(cause)
        return created

    def _add(self, cause: RootCause) -> RootCause:
        if cause.source == RootCauseSource.AI and cause.status != RootCauseStatus.SUSPECTED:
            raise AiStatusRefused(f"An AI root cause must start as suspected, not {cause.status}.")
        self.causes.add(cause)
        self.session.flush()  # the id, for the audit event
        return cause

    # --- the engineer's way in --------------------------------------------------------

    def change_status(
        self, root_cause_id: int, new_status: RootCauseStatus, note: str | None
    ) -> RootCause:
        authorize(self.session, Permission.ROOTCAUSE_CONFIRM, "change a root cause's status")
        cause = self.get(root_cause_id)
        old_status = cause.status
        note = (note or "").strip() or None
        if new_status == old_status:
            raise RequestRejected(409, f"The root cause is already {old_status}.")
        if new_status not in ALLOWED[old_status]:
            allowed = ", ".join(sorted(ALLOWED[old_status]))
            raise RequestRejected(
                409, f"A {old_status} root cause can't become {new_status} (allowed: {allowed})."
            )
        if new_status in NOTE_REQUIRED and note is None:
            raise RuleViolation("note", f"Say why the root cause is {new_status}.")

        cause.status = new_status
        cause.status_note = note
        cause.status_changed_by = self.audit.actor
        cause.status_changed_at = datetime.now(UTC)
        self.audit.record(
            action="root_cause.status_changed",
            entity_type=ENTITY,
            entity_id=cause.id,
            before={"status": old_status.value, "incident_id": cause.incident_id},
            after={"status": new_status.value, "incident_id": cause.incident_id},
            note=note,
        )
        self.session.commit()
        if RootCauseStatus.CONFIRMED in (old_status, new_status):
            # The confirmed cause is part of the similar-incidents profile (OPS-41).
            IncidentIndexService(self.session).queue_embed(cause.incident_id)
        return cause
