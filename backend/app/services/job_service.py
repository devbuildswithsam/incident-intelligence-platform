"""Creating, reading and retrying background jobs (ADR 0009).

`enqueue` stores a job with one "pending" row per step and returns at once.
The worker process runs it later. With JOB_EXECUTION=inline (tests, quick
experiments) it runs straight away instead, inside the caller's request.

`answer` resumes a job that is waiting for a person (OPS-64); and
`expire_questions` gives the default answer to questions nobody answered in
time, so a waiting job never hangs forever.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.core.request_context import current_request_id, signed_in_actor
from app.jobs.registry import get_job_type
from app.jobs.runner import run_job
from app.models.job import Job, JobStatus, JobStep, StepStatus
from app.repositories.job_repository import JobRepository
from app.services.audit_service import AuditService

ENTITY = "job"
TIMEOUT_ACTOR = "incident-intelligence (timeout)"


class JobService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.jobs = JobRepository(session)
        self.audit = audit or AuditService(session)

    def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any],
        incident_id: int | None = None,
        *,
        claim: bool = False,
    ) -> Job:
        """Store a new queued job (commits). Unknown job types raise UnknownJobType.

        `claim=True` stores it as already "running" instead, so no worker takes
        it: the caller runs it itself with `run_job` (a CLI that shows progress).
        """
        definition = get_job_type(job_type)
        job = self.jobs.add(
            Job(
                type=job_type,
                status=JobStatus.QUEUED,
                incident_id=incident_id,
                payload=payload,
                attempts=0,
                requested_by=signed_in_actor(),
                request_id=current_request_id(),
                steps=[
                    JobStep(position=index, name=step.name, status=StepStatus.PENDING)
                    for index, step in enumerate(definition.steps, start=1)
                ],
            )
        )
        if claim:
            job.status = JobStatus.RUNNING
            job.attempts = 1
            job.started_at = job.heartbeat_at = datetime.now(UTC)
        self.session.commit()
        if claim:
            return job
        return self._run_inline_if_configured(job)

    def get(self, job_id: int) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise NotFoundError("Job", job_id)
        return job

    def list_recent(self, incident_id: int | None = None, limit: int = 20) -> list[Job]:
        return self.jobs.list_recent(incident_id, limit)

    def retry(self, job_id: int) -> Job:
        """Queue a failed job again. It continues at its failed step."""
        job = self.get(job_id)
        if job.status != JobStatus.FAILED:
            raise RequestRejected(
                409, f"Only failed jobs can be retried (this one is {job.status})."
            )
        for step in job.steps:
            if step.status in (StepStatus.FAILED, StepStatus.RUNNING):
                step.status = StepStatus.PENDING
                step.started_at = step.finished_at = None
                step.message = None
        previous_error = job.error
        job.status = JobStatus.QUEUED
        job.error = None
        job.finished_at = None
        self.audit.record(
            action="job.retried",
            entity_type=ENTITY,
            entity_id=job.id,
            before={"status": JobStatus.FAILED.value, "error": previous_error},
            after={"status": JobStatus.QUEUED.value},
        )
        self.session.commit()
        return self._run_inline_if_configured(job)

    def answer(self, job_id: int, option: str, *, timed_out: bool = False) -> Job:
        """Answer a waiting job's question and queue it again (OPS-64).

        The answer goes into the job's state under the step's name; the
        workflow resumes with it (LangGraph `Command(resume=...)`, IIAPP-5),
        so the step that asked gets it back from `interrupt`. Audited.
        """
        job = self.get(job_id)
        if job.status != JobStatus.WAITING or not job.question:
            raise RequestRejected(
                409, f"This job isn't waiting for an answer (it is {job.status})."
            )
        question = job.question
        allowed = [choice["id"] for choice in question["options"]]
        if option not in allowed:
            raise RequestRejected(
                422, f"Unknown answer {option!r}. Choose one of: {', '.join(allowed)}."
            )
        audit = AuditService(self.session, actor=TIMEOUT_ACTOR) if timed_out else self.audit
        state = dict(job.result or {})
        answers = dict(state.get("answers", {}))
        answers[question["step"]] = {
            "option": option,
            "by": audit.actor,
            "at": datetime.now(UTC).isoformat(),
            "timed_out": timed_out,
        }
        state["answers"] = answers
        for step in job.steps:
            if step.status == StepStatus.WAITING:
                step.status = StepStatus.PENDING
                step.started_at = step.finished_at = None
                step.message = None
        job.result = state
        job.question = None
        job.status = JobStatus.QUEUED
        audit.record(
            action="job.timed_out" if timed_out else "job.answered",
            entity_type=ENTITY,
            entity_id=job.id,
            before={"status": JobStatus.WAITING.value, "question": question["question"]},
            after={"status": JobStatus.QUEUED.value, "step": question["step"], "answer": option},
        )
        self.session.commit()
        return self._run_inline_if_configured(job)

    def expire_questions(self, now: datetime | None = None) -> list[Job]:
        """Give the default answer to every question past its deadline (OPS-64)."""
        now = now or datetime.now(UTC)
        expired = [
            job
            for job in self.jobs.waiting()
            if job.question and datetime.fromisoformat(job.question["deadline"]) <= now
        ]
        return [self.answer(job.id, job.question["default"], timed_out=True) for job in expired]

    def _run_inline_if_configured(self, job: Job) -> Job:
        if get_settings().job_execution == "inline":
            return run_job(self.session, job)
        return job
