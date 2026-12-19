"""Engineer feedback on RCA reports and validated resolutions (OPS-33).

Both are engineer writes, so both are in the audit log:
`report_feedback.created` and `validated_resolution.saved` (with the old and
new text). A report rating also goes to LangSmith as feedback on the
investigation's traces when tracing is on (IIAPP-9), its comment redacted.
A resolution can only link a root cause that belongs to the same
incident and has been **confirmed** by an engineer.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.llm.tracing import send_feedback
from app.core.config import get_settings
from app.core.errors import NotFoundError, RequestRejected, RuleViolation
from app.models.feedback import Rating, ReportFeedback, ValidatedResolution
from app.models.llm_call import LlmCall
from app.models.root_cause import RootCause, RootCauseStatus
from app.repositories.feedback_repository import FeedbackRepository
from app.repositories.incident_repository import IncidentRepository
from app.schemas.feedback import (
    FeedbackCreate,
    PromptFeedbackSummary,
    ResolutionSave,
)
from app.services.audit_service import AuditService, snapshot
from app.services.incident_index_service import IncidentIndexService

FEEDBACK_KEY = "engineer_rating"
RATING_SCORES = {Rating.USEFUL: 1.0, Rating.PARTLY: 0.5, Rating.NOT_USEFUL: 0.0}


class FeedbackService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.repository = FeedbackRepository(session)
        self.incidents = IncidentRepository(session)
        self.audit = audit or AuditService(session)

    # --- report feedback ------------------------------------------------------------

    def add_feedback(self, report_id: int, data: FeedbackCreate) -> ReportFeedback:
        report = self.repository.get_report(report_id)
        if report is None:
            raise NotFoundError("Report", report_id)
        feedback = ReportFeedback(
            report_id=report.id,
            incident_id=report.incident_id,
            rating=data.rating,
            comment=(data.comment or "").strip() or None,
            schema_version=report.schema_version,
            prompt_version=report.prompt_version,
            model=report.model,
            created_by=self.audit.actor,
        )
        self.repository.add(feedback)
        self.session.flush()
        self.audit.record_created("report_feedback", feedback.id, snapshot(feedback))
        self.session.commit()
        self._to_langsmith(report.investigation_id, feedback)
        return feedback

    def _to_langsmith(self, investigation_id: int | None, feedback: ReportFeedback) -> None:
        """Online feedback (IIAPP-9): the rating, as feedback on the traces of the
        investigation's model calls, when they were traced to LangSmith."""
        if investigation_id is None:
            return
        run_ids = self.session.scalars(
            select(LlmCall.trace_run_id).where(
                LlmCall.investigation_id == investigation_id, LlmCall.trace_run_id.is_not(None)
            )
        ).all()
        send_feedback(
            get_settings(),
            [run_id for run_id in run_ids if run_id],
            FEEDBACK_KEY,
            RATING_SCORES[feedback.rating],
            feedback.comment,
        )

    def list_feedback(self, report_id: int) -> list[ReportFeedback]:
        if self.repository.get_report(report_id) is None:
            raise NotFoundError("Report", report_id)
        return self.repository.list_for_report(report_id)

    def summary_by_prompt(self) -> list[PromptFeedbackSummary]:
        counts: dict[str, dict[Rating, int]] = {}
        for prompt, rating, count in self.repository.counts_by_prompt():
            counts.setdefault(prompt, {})[rating] = count
        rows = []
        for prompt, by_rating in counts.items():
            total = sum(by_rating.values())
            useful = by_rating.get(Rating.USEFUL, 0)
            rows.append(
                PromptFeedbackSummary(
                    prompt_version=prompt,
                    useful=useful,
                    partly=by_rating.get(Rating.PARTLY, 0),
                    not_useful=by_rating.get(Rating.NOT_USEFUL, 0),
                    total=total,
                    useful_share=round(useful / total, 4),
                )
            )
        return rows

    # --- validated resolution ---------------------------------------------------------

    def get_resolution(self, incident_id: int) -> ValidatedResolution | None:
        self._require_incident(incident_id)
        return self.repository.resolution_for_incident(incident_id)

    def save_resolution(self, incident_id: int, data: ResolutionSave) -> ValidatedResolution:
        """Create or replace the incident's validated resolution."""
        self._require_incident(incident_id)
        if data.root_cause_id is not None:
            self._require_confirmed_cause(incident_id, data.root_cause_id)

        resolution = self.repository.resolution_for_incident(incident_id)
        before = snapshot(resolution) if resolution else None
        if resolution is None:
            resolution = ValidatedResolution(
                incident_id=incident_id,
                text=data.text.strip(),
                root_cause_id=data.root_cause_id,
                created_by=self.audit.actor,
                updated_by=self.audit.actor,
            )
            self.repository.add(resolution)
        else:
            resolution.text = data.text.strip()
            resolution.root_cause_id = data.root_cause_id
            resolution.updated_by = self.audit.actor
        self.session.flush()
        after = snapshot(resolution, exclude={"created_at", "updated_at"})
        self.audit.record(
            action="validated_resolution.saved",
            entity_type="validated_resolution",
            entity_id=resolution.id,
            before=(
                {k: v for k, v in before.items() if k not in {"created_at", "updated_at"}}
                if before
                else None
            ),
            after=after,
        )
        self.session.commit()
        self.session.refresh(resolution)
        # The resolution is part of the similar-incidents profile (OPS-41).
        IncidentIndexService(self.session).queue_embed(incident_id)
        return resolution

    def _require_confirmed_cause(self, incident_id: int, root_cause_id: int) -> None:
        cause = self.session.get(RootCause, root_cause_id)
        if cause is None or cause.incident_id != incident_id:
            raise RuleViolation(
                "root_cause_id", "This root cause doesn't belong to the incident.", root_cause_id
            )
        if cause.status != RootCauseStatus.CONFIRMED:
            raise RequestRejected(
                409,
                f"Root cause {cause.id} is {cause.status}; only a confirmed cause can be linked.",
            )

    def _require_incident(self, incident_id: int) -> None:
        if self.incidents.get(incident_id) is None:
            raise NotFoundError("Incident", incident_id)
