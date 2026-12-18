"""Database queries for background jobs. No business rules, no commits."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.job import Job, JobStatus


class JobRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, job_id: int) -> Job | None:
        return self.session.get(Job, job_id)

    def add(self, job: Job) -> Job:
        self.session.add(job)
        return job

    def next_queued_for_update(self) -> Job | None:
        """The oldest queued job, locked for this transaction.

        FOR UPDATE SKIP LOCKED: if another worker has already locked a job,
        skip it instead of waiting. So two workers never take the same job,
        and neither blocks the other.
        """
        query = (
            select(Job)
            .where(Job.status == JobStatus.QUEUED)
            .order_by(Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return self.session.scalars(query).first()

    def waiting(self) -> list[Job]:
        """Jobs waiting for a person's answer (OPS-64), oldest first."""
        query = select(Job).where(Job.status == JobStatus.WAITING).order_by(Job.id)
        return list(self.session.scalars(query))

    def running_with_heartbeat_before(self, cutoff: datetime) -> list[Job]:
        """Running jobs that haven't shown progress since `cutoff` (or ever)."""
        query = select(Job).where(
            Job.status == JobStatus.RUNNING,
            (Job.heartbeat_at < cutoff) | Job.heartbeat_at.is_(None),
        )
        return list(self.session.scalars(query))

    def queued_for_incident(self, job_type: str, incident_id: int) -> Job | None:
        """A job of this type for this incident that hasn't started yet."""
        query = (
            select(Job)
            .where(
                Job.type == job_type,
                Job.incident_id == incident_id,
                Job.status == JobStatus.QUEUED,
            )
            .limit(1)
        )
        return self.session.scalars(query).first()

    def latest_of_type(
        self, job_type: str, statuses: Sequence[JobStatus] | None = None
    ) -> Job | None:
        """The newest job of this type (optionally only with one of these statuses)."""
        query = select(Job).where(Job.type == job_type).order_by(Job.id.desc()).limit(1)
        if statuses:
            query = query.where(Job.status.in_(statuses))
        return self.session.scalars(query).first()

    def list_recent(self, incident_id: int | None = None, limit: int = 20) -> list[Job]:
        """Newest first, optionally only one incident's jobs."""
        query = select(Job).order_by(Job.id.desc()).limit(limit)
        if incident_id is not None:
            query = query.where(Job.incident_id == incident_id)
        return list(self.session.scalars(query))
