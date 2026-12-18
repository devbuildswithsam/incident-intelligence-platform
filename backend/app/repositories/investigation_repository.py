"""Database queries for investigations and their RCA reports. No commits."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.investigation import Investigation, RcaReportRecord
from app.models.job import Job, JobStatus


class InvestigationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, investigation_id: int) -> Investigation | None:
        return self.session.get(Investigation, investigation_id)

    def add(self, investigation: Investigation) -> Investigation:
        self.session.add(investigation)
        return investigation

    def list_for_incident(self, incident_id: int, limit: int = 50) -> list[Investigation]:
        """Newest first."""
        query = (
            select(Investigation)
            .where(Investigation.incident_id == incident_id)
            .order_by(Investigation.id.desc())
            .limit(limit)
        )
        return list(self.session.scalars(query))

    def active_for_incident(self, incident_id: int) -> Investigation | None:
        """An investigation of this incident whose job is queued, running or
        waiting for the engineer's answer (OPS-64)."""
        query = (
            select(Investigation)
            .join(Job, Investigation.job_id == Job.id)
            .where(
                Investigation.incident_id == incident_id,
                Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.WAITING]),
            )
            .limit(1)
        )
        return self.session.scalars(query).first()

    def add_report(self, report: RcaReportRecord) -> RcaReportRecord:
        self.session.add(report)
        return report
