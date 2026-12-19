"""Running jobs: claim the next one, run its steps, record progress.

Each state change is committed straight away, so the API (in another process)
can show live progress: "step 2 of 5 running since 10:42:03".
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.permissions import acting_principal
from app.core.request_context import acting_as, using_request_id
from app.jobs.registry import MAX_MESSAGE, JobContext, UnknownJobType, get_job_type
from app.models.job import Job, JobStatus, StepStatus
from app.repositories.job_repository import JobRepository

logger = logging.getLogger(__name__)

INTERRUPTED = "Interrupted: the worker stopped while this job was running. Retry to continue."


def now() -> datetime:
    return datetime.now(UTC)


def describe_error(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"[:MAX_MESSAGE]


def claim_next_job(session: Session) -> Job | None:
    """Take the oldest queued job and mark it running. None if there's nothing to do."""
    job = JobRepository(session).next_queued_for_update()
    if job is None:
        session.rollback()  # end the transaction (releases nothing: no lock was taken)
        return None
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.started_at = job.heartbeat_at = now()
    job.finished_at = None
    session.commit()  # releases the row lock; the job is now ours
    return job


def run_job(session: Session, job: Job) -> Job:
    """Run the job's unfinished steps in order. Never raises for a failing step.

    Its audit events name whoever queued it (OPS-85), not the worker.
    """
    # Its log lines carry the ID of the request that queued it (OPS-91), and it
    # acts with the permissions of whoever queued it (IIAPP-6).
    from app.services.authorization import principal_for  # services import the job system

    principal = principal_for(session, job.requested_by, (job.payload or {}).get("permissions"))
    with (
        acting_as(job.requested_by),
        acting_principal(principal),
        using_request_id(job.request_id or f"job-{job.id}"),
    ):
        return _run_job(session, job)


def _run_job(session: Session, job: Job) -> Job:
    try:
        job_type = get_job_type(job.type)
    except UnknownJobType as error:
        return fail_job(session, job, str(error))
    if [row.name for row in job.steps] != [step.name for step in job_type.steps]:
        # Created before the job type's steps changed (e.g. OPS-42 added two to
        # "investigation"): it can't continue where it stopped.
        return fail_job(
            session,
            job,
            f"This {job.type} job was created with an older list of steps and can't be "
            "resumed. Start a new one instead.",
        )

    if job.status != JobStatus.RUNNING:  # inline runs skip claim_next_job
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.started_at = now()
    if job_type.run is not None:  # a LangGraph workflow (IIAPP-5)
        return job_type.run(session, job)
    state = dict(job.result or {})

    for row, definition in zip(job.steps, job_type.steps, strict=True):
        if row.status == StepStatus.SUCCEEDED:
            continue  # done in an earlier attempt
        row.status = StepStatus.RUNNING
        row.started_at = job.heartbeat_at = now()
        row.finished_at = None
        row.message = None
        session.commit()

        context = JobContext(session=session, job=job, step=row, state=state)
        try:
            message = definition.run(context)
        except Exception as error:  # a failing step must not stop the worker
            logger.exception("Job %s step %s failed", job.id, row.name)
            session.rollback()  # undo the step's unfinished work
            row.status = StepStatus.FAILED
            row.finished_at = now()
            row.message = describe_error(error)
            return fail_job(session, job, f"Step '{row.name}' failed: {describe_error(error)}")

        row.status = StepStatus.SUCCEEDED
        row.finished_at = job.heartbeat_at = now()
        if message is not None:
            row.message = message[:MAX_MESSAGE]
        job.result = dict(state)  # a new dict, so SQLAlchemy sees the change
        session.commit()

    job.status = JobStatus.SUCCEEDED
    job.finished_at = now()
    job.error = None
    session.commit()
    return job


def fail_job(session: Session, job: Job, error: str) -> Job:
    job.status = JobStatus.FAILED
    job.error = error[:MAX_MESSAGE]
    job.finished_at = now()
    session.commit()
    return job


def fail_stale_jobs(session: Session, stale_after: timedelta) -> list[Job]:
    """Mark "running" jobs with no recent progress as failed (they were interrupted).

    Called when a worker starts: a job left "running" by a crashed or stopped
    worker would otherwise look busy forever. Its running step is failed too,
    so a retry continues there.
    """
    jobs = JobRepository(session).running_with_heartbeat_before(now() - stale_after)
    for job in jobs:
        for step in job.steps:
            if step.status == StepStatus.RUNNING:
                step.status = StepStatus.FAILED
                step.finished_at = now()
                step.message = INTERRUPTED
        job.status = JobStatus.FAILED
        job.error = INTERRUPTED
        job.finished_at = now()
    session.commit()
    return jobs
