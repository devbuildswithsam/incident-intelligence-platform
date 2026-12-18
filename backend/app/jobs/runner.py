"""Running jobs: claim the next one, run its steps, record progress.

Each state change is committed straight away, so the API (in another process)
can show live progress: "step 2 of 5 running since 10:42:03".
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.request_context import acting_as, using_request_id
from app.jobs.registry import MAX_MESSAGE, JobContext, Pause, UnknownJobType, get_job_type
from app.models.job import Job, JobStatus, StepStatus
from app.repositories.job_repository import JobRepository

logger = logging.getLogger(__name__)

INTERRUPTED = "Interrupted: the worker stopped while this job was running. Retry to continue."


def _now() -> datetime:
    return datetime.now(UTC)


def _describe(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"[:MAX_MESSAGE]


def claim_next_job(session: Session) -> Job | None:
    """Take the oldest queued job and mark it running. None if there's nothing to do."""
    job = JobRepository(session).next_queued_for_update()
    if job is None:
        session.rollback()  # end the transaction (releases nothing: no lock was taken)
        return None
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.started_at = job.heartbeat_at = _now()
    job.finished_at = None
    session.commit()  # releases the row lock; the job is now ours
    return job


def run_job(session: Session, job: Job) -> Job:
    """Run the job's unfinished steps in order. Never raises for a failing step.

    Its audit events name whoever queued it (OPS-85), not the worker.
    """
    # Its log lines carry the ID of the request that queued it (OPS-91).
    with acting_as(job.requested_by), using_request_id(job.request_id or f"job-{job.id}"):
        return _run_job(session, job)


def _run_job(session: Session, job: Job) -> Job:
    try:
        job_type = get_job_type(job.type)
    except UnknownJobType as error:
        return _fail_job(session, job, str(error))
    if [row.name for row in job.steps] != [step.name for step in job_type.steps]:
        # Created before the job type's steps changed (e.g. OPS-42 added two to
        # "investigation"): it can't continue where it stopped.
        return _fail_job(
            session,
            job,
            f"This {job.type} job was created with an older list of steps and can't be "
            "resumed. Start a new one instead.",
        )

    if job.status != JobStatus.RUNNING:  # inline runs skip claim_next_job
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.started_at = _now()
    state = dict(job.result or {})

    for row, definition in zip(job.steps, job_type.steps, strict=True):
        if row.status in (StepStatus.SUCCEEDED, StepStatus.SKIPPED):
            continue  # done (or decided) in an earlier attempt
        row.status = StepStatus.RUNNING
        row.started_at = job.heartbeat_at = _now()
        row.finished_at = None
        row.message = None
        session.commit()

        context = JobContext(session=session, job=job, step=row, state=state)
        try:
            skip = definition.should_run(context) if definition.should_run else None
            if skip is not None:
                row.status = StepStatus.SKIPPED
                row.finished_at = job.heartbeat_at = _now()
                row.message = skip[:MAX_MESSAGE]
                job.result = dict(state)  # the check may have recorded why
                session.commit()
                continue
            message = definition.run(context)
        except Pause as pause:  # the step asks a person (OPS-64): wait for the answer
            return _wait(session, job, row, state, pause)
        except Exception as error:  # a failing step must not stop the worker
            logger.exception("Job %s step %s failed", job.id, row.name)
            session.rollback()  # undo the step's unfinished work
            row.status = StepStatus.FAILED
            row.finished_at = _now()
            row.message = _describe(error)
            return _fail_job(session, job, f"Step '{row.name}' failed: {_describe(error)}")

        row.status = StepStatus.SUCCEEDED
        row.finished_at = job.heartbeat_at = _now()
        if message is not None:
            row.message = message[:MAX_MESSAGE]
        job.result = dict(state)  # a new dict, so SQLAlchemy sees the change
        session.commit()

    job.status = JobStatus.SUCCEEDED
    job.finished_at = _now()
    job.error = None
    session.commit()
    return job


def _wait(session: Session, job: Job, row, state: dict, pause: Pause) -> Job:
    """Stop the job until someone answers. Whatever the step saved so far is kept."""
    from app.services.audit_service import AuditService  # services import the job system

    now = _now()
    question = {
        "step": row.name,
        "question": pause.question,
        "options": [{"id": option.id, "label": option.label} for option in pause.options],
        "default": pause.default,
        "asked_at": now.isoformat(),
        "deadline": (now + timedelta(minutes=pause.timeout_minutes)).isoformat(),
    }
    row.status = StepStatus.WAITING
    row.message = f"Waiting for an answer: {pause.question}"[:MAX_MESSAGE]
    row.finished_at = None
    job.status = JobStatus.WAITING
    job.question = question
    job.result = dict(state)
    job.heartbeat_at = now
    AuditService(session, actor="opspilot").record(
        action="job.waiting", entity_type="job", entity_id=job.id, after=question
    )
    session.commit()
    return job


def _fail_job(session: Session, job: Job, error: str) -> Job:
    job.status = JobStatus.FAILED
    job.error = error[:MAX_MESSAGE]
    job.finished_at = _now()
    session.commit()
    return job


def fail_stale_jobs(session: Session, stale_after: timedelta) -> list[Job]:
    """Mark "running" jobs with no recent progress as failed (they were interrupted).

    Called when a worker starts: a job left "running" by a crashed or stopped
    worker would otherwise look busy forever. Its running step is failed too,
    so a retry continues there.
    """
    jobs = JobRepository(session).running_with_heartbeat_before(_now() - stale_after)
    for job in jobs:
        for step in job.steps:
            if step.status == StepStatus.RUNNING:
                step.status = StepStatus.FAILED
                step.finished_at = _now()
                step.message = INTERRUPTED
        job.status = JobStatus.FAILED
        job.error = INTERRUPTED
        job.finished_at = _now()
    session.commit()
    return jobs
