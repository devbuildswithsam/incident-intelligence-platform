"""Database queries for report feedback and validated resolutions. No commits."""

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.feedback import Rating, ReportFeedback, ValidatedResolution
from app.models.investigation import RcaReportRecord


class FeedbackRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_report(self, report_id: int) -> RcaReportRecord | None:
        return self.session.get(RcaReportRecord, report_id)

    def add(self, item: ReportFeedback | ValidatedResolution) -> None:
        self.session.add(item)

    def list_for_report(self, report_id: int) -> list[ReportFeedback]:
        query = (
            select(ReportFeedback)
            .where(ReportFeedback.report_id == report_id)
            .order_by(ReportFeedback.id)
        )
        return list(self.session.scalars(query))

    def counts_by_prompt(self) -> list[tuple[str, Rating, int]]:
        """(prompt_version, rating, count) for every combination that has feedback."""
        query = (
            select(ReportFeedback.prompt_version, ReportFeedback.rating, func.count())
            .group_by(ReportFeedback.prompt_version, ReportFeedback.rating)
            .order_by(ReportFeedback.prompt_version)
        )
        return [(prompt, rating, count) for prompt, rating, count in self.session.execute(query)]

    def resolutions_for_incidents(
        self, incident_ids: Iterable[int]
    ) -> dict[int, ValidatedResolution]:
        ids = list(incident_ids)
        if not ids:
            return {}
        query = select(ValidatedResolution).where(ValidatedResolution.incident_id.in_(ids))
        return {resolution.incident_id: resolution for resolution in self.session.scalars(query)}

    def resolution_for_incident(self, incident_id: int) -> ValidatedResolution | None:
        query = select(ValidatedResolution).where(ValidatedResolution.incident_id == incident_id)
        return self.session.scalars(query).first()
