"""Load the synthetic sample incidents into the database (idempotent).

- Incidents whose INC- code already exists are skipped, never overwritten.
- Each new incident gets an `incident.created` audit event (actor "seed").
- Everything is one transaction: all new incidents are saved, or none.
- Afterwards the INC- counter is moved past the highest code in the table,
  so the next incident created through the API doesn't collide.
- Past incidents can come with the root cause their (fictional) review
  confirmed and their validated resolution (OPS-41). These are added to the
  incident, new or existing, unless it already has a validated resolution
  (an engineer's own is never overwritten). The cause is stored as an
  engineer's, already **confirmed**, with a note that says it's sample data:
  it records a decision people made in the past, not one the AI made.
  Afterwards, `python -m app.scripts.embed_incidents` makes them searchable.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.feedback import ValidatedResolution
from app.models.incident import Incident
from app.models.root_cause import RootCause, RootCauseSource, RootCauseStatus
from app.repositories.feedback_repository import FeedbackRepository
from app.repositories.root_cause_repository import RootCauseRepository
from app.schemas.sample_data import SampleIncident, SampleIncidentFile
from app.services.audit_service import AuditService, snapshot

SEED_ACTOR = "seed"
SEED_NOTE = "Synthetic sample data (sample_data/incidents)"
REVIEW_NOTE = "Confirmed in the post-incident review (synthetic sample data)."


@dataclass
class SeedResult:
    created: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    # Incidents that got their confirmed root cause and validated resolution now.
    resolved: list[str] = field(default_factory=list)


def load_sample_file(path: Path) -> SampleIncidentFile:
    """Read and validate a sample file. Raises FileNotFoundError or ValidationError."""
    return SampleIncidentFile.model_validate_json(path.read_text(encoding="utf-8"))


class SampleDataService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.audit = AuditService(session, actor=SEED_ACTOR)

    def seed_incidents(self, data: SampleIncidentFile) -> SeedResult:
        result = SeedResult()
        codes = [item.external_ref for item in data.incidents]
        existing = set(
            self.session.scalars(
                select(Incident.external_ref).where(Incident.external_ref.in_(codes))
            )
        )

        for item in data.incidents:
            if item.external_ref in existing:
                result.skipped.append(item.external_ref)
                found = self.session.scalars(
                    select(Incident).where(Incident.external_ref == item.external_ref)
                ).one()
                self._add_review(found, item, result)
                continue

            incident = Incident(**item.model_dump(exclude={"root_cause", "resolution"}))
            # Make the list page look natural: "created" when it was detected.
            incident.created_at = incident.updated_at = (
                item.detected_at or item.started_at or datetime.now(UTC)
            )
            self.session.add(incident)
            self.session.flush()  # get the id for the audit event
            self.audit.record_created("incident", incident.id, snapshot(incident), note=SEED_NOTE)
            result.created.append(item.external_ref)
            self._add_review(incident, item, result)

        self._move_counter_past_existing_codes()
        self.session.commit()
        return result

    def _add_review(self, incident: Incident, item: SampleIncident, result: SeedResult) -> None:
        """The confirmed root cause and validated resolution, if the sample has them
        and the incident has no validated resolution yet."""
        if item.root_cause is None and item.resolution is None:
            return
        if FeedbackRepository(self.session).resolution_for_incident(incident.id) is not None:
            return
        cause = None
        if item.root_cause is not None:
            cause = RootCause(
                incident_id=incident.id,
                title=item.root_cause.title,
                description=item.root_cause.description,
                source=RootCauseSource.ENGINEER,
                status=RootCauseStatus.CONFIRMED,
                evidence_ids=[],
                status_note=REVIEW_NOTE,
                status_changed_by=SEED_ACTOR,
                status_changed_at=item.resolved_at,
                created_by=SEED_ACTOR,
            )
            RootCauseRepository(self.session).add(cause)
            self.session.flush()
            self.audit.record_created("root_cause", cause.id, snapshot(cause), note=SEED_NOTE)
        if item.resolution is not None:
            resolution = ValidatedResolution(
                incident_id=incident.id,
                text=item.resolution,
                root_cause_id=cause.id if cause else None,
                created_by=SEED_ACTOR,
                updated_by=SEED_ACTOR,
            )
            FeedbackRepository(self.session).add(resolution)
            self.session.flush()
            self.audit.record(
                action="validated_resolution.saved",
                entity_type="validated_resolution",
                entity_id=resolution.id,
                after=snapshot(resolution, exclude={"created_at", "updated_at"}),
                note=SEED_NOTE,
            )
        result.resolved.append(item.external_ref)

    def _move_counter_past_existing_codes(self) -> None:
        """Make the next generated code higher than every INC- code in the table.

        setval(seq, n) means "the next value is n + 1". GREATEST keeps the
        counter where it is if it's already further along.
        """
        self.session.execute(
            text(
                """
                SELECT setval(
                    'incident_ref_seq',
                    GREATEST(
                        (SELECT last_value FROM incident_ref_seq),
                        COALESCE(
                            (SELECT max(substring(external_ref FROM '^INC-([0-9]+)$')::bigint)
                             FROM incidents),
                            0
                        )
                    )
                )
                """
            )
        )
