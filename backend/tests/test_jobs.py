"""Tests for the background job system (OPS-27)."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.jobs import worker as worker_module
from app.jobs.registry import JobStepDef, JobType, register
from app.jobs.runner import INTERRUPTED, claim_next_job, fail_stale_jobs, run_job
from app.models.audit_event import AuditEvent
from app.models.job import Job, JobStatus, StepStatus
from app.models.log_file import LogFileStatus
from app.repositories.job_repository import JobRepository
from app.services.job_service import JobService
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")

LOG = b"".join(b"2026-10-02 03:20:4%d ERROR checkout timeout %d\n" % (n, n) for n in range(5))

# A job type for these tests: three steps that record they ran; "check" fails
# while the payload says so.
RUNS: list[str] = []


def _first(context):
    RUNS.append("first")
    context.state["first"] = 41
    return "first done"


def _check(context):
    RUNS.append("check")
    if context.payload.get("fail") and context.job.attempts == 1:
        raise ValueError("disk on fire")
    context.state["check"] = context.state["first"] + 1  # uses the earlier step's result
    return None


def _last(context):
    RUNS.append("last")
    context.progress("almost there")
    return "all done"


register(
    JobType(
        "test_three_steps",
        (JobStepDef("first", _first), JobStepDef("check", _check), JobStepDef("last", _last)),
    )
)


@pytest.fixture(autouse=True)
def reset_runs():
    RUNS.clear()


@pytest.fixture
def worker_mode(monkeypatch):
    """Jobs wait in the queue, as in production (tests normally run them inline)."""
    monkeypatch.setattr(get_settings(), "job_execution", "worker")


def run_worker_once(db_session: Session) -> int:
    worker = worker_module.Worker(session_factory=lambda: nullcontext(db_session))
    return worker.run_until_empty()


# --- Queueing and running --------------------------------------------------------------------


@pytest.mark.usefixtures("worker_mode")
def test_a_new_job_is_queued_with_pending_steps(db_session):
    job = JobService(db_session).enqueue("test_three_steps", {"x": 1})

    assert job.status == JobStatus.QUEUED
    assert job.attempts == 0
    assert [(s.position, s.name, s.status) for s in job.steps] == [
        (1, "first", StepStatus.PENDING),
        (2, "check", StepStatus.PENDING),
        (3, "last", StepStatus.PENDING),
    ]
    assert RUNS == []


@pytest.mark.usefixtures("worker_mode")
def test_the_worker_runs_queued_jobs_in_order(db_session):
    first = JobService(db_session).enqueue("test_three_steps", {})
    second = JobService(db_session).enqueue("test_three_steps", {})

    assert run_worker_once(db_session) == 2

    for job in (first, second):
        db_session.refresh(job)
        assert job.status == JobStatus.SUCCEEDED
        assert job.attempts == 1
        assert job.result == {"first": 41, "check": 42}
        assert [s.status for s in job.steps] == [StepStatus.SUCCEEDED] * 3
        assert [s.message for s in job.steps] == ["first done", None, "all done"]
        assert job.started_at <= job.finished_at
    assert RUNS == ["first", "check", "last"] * 2


def test_inline_mode_runs_the_job_at_once(db_session):
    job = JobService(db_session).enqueue("test_three_steps", {})

    assert job.status == JobStatus.SUCCEEDED
    assert RUNS == ["first", "check", "last"]


def test_a_failing_step_fails_the_job_and_stops(db_session):
    job = JobService(db_session).enqueue("test_three_steps", {"fail": True})

    assert job.status == JobStatus.FAILED
    assert job.error == "Step 'check' failed: ValueError: disk on fire"
    assert [s.status for s in job.steps] == [
        StepStatus.SUCCEEDED,
        StepStatus.FAILED,
        StepStatus.PENDING,
    ]
    assert job.steps[1].message == "ValueError: disk on fire"
    assert RUNS == ["first", "check"]


def test_retry_continues_at_the_failed_step(db_session):
    service = JobService(db_session)
    job = service.enqueue("test_three_steps", {"fail": True})
    RUNS.clear()

    job = service.retry(job.id)

    assert job.status == JobStatus.SUCCEEDED
    assert RUNS == ["check", "last"]  # "first" isn't run again
    assert job.result == {"first": 41, "check": 42}  # its result was kept
    assert job.attempts == 2
    assert job.error is None
    event = db_session.scalars(select(AuditEvent).where(AuditEvent.action == "job.retried")).one()
    assert event.entity_id == str(job.id)
    assert event.before["error"].startswith("Step 'check' failed")


def test_an_unknown_job_type_fails_the_job(db_session):
    job = Job(type="no_such_type", payload={}, attempts=0, steps=[])
    db_session.add(job)
    db_session.commit()

    run_job(db_session, job)

    assert job.status == JobStatus.FAILED
    assert job.error == "Unknown job type 'no_such_type'."


# --- Claiming --------------------------------------------------------------------------------


@pytest.mark.usefixtures("worker_mode")
def test_claiming_takes_the_oldest_queued_job(db_session):
    older = JobService(db_session).enqueue("test_three_steps", {})
    JobService(db_session).enqueue("test_three_steps", {})

    claimed = claim_next_job(db_session)

    assert claimed.id == older.id
    assert claimed.status == JobStatus.RUNNING
    assert claimed.attempts == 1
    assert claimed.heartbeat_at is not None


def test_claiming_with_nothing_queued_returns_none(db_session):
    db_session.execute(text("UPDATE jobs SET status = 'succeeded' WHERE status = 'queued'"))
    assert claim_next_job(db_session) is None


def test_two_workers_never_get_the_same_job(db_engine):
    """SKIP LOCKED: a job locked by one worker is skipped by the other.

    Uses real, committed rows on two connections (the normal test session
    can't show this), and deletes them at the end.
    """
    with Session(db_engine) as setup:
        jobs = [Job(type="test_three_steps", payload={}, attempts=0) for _ in range(2)]
        setup.add_all(jobs)
        setup.commit()
        ids = [job.id for job in jobs]
    try:
        with Session(db_engine) as worker_a, Session(db_engine) as worker_b:
            # Worker A is in the middle of claiming: it holds the lock.
            locked = JobRepository(worker_a).next_queued_for_update()
            claimed_by_b = claim_next_job(worker_b)

            assert locked is not None and claimed_by_b is not None
            assert locked.id in ids and claimed_by_b.id in ids
            assert locked.id != claimed_by_b.id
            worker_a.rollback()
    finally:
        with Session(db_engine) as cleanup:
            cleanup.execute(delete(Job).where(Job.id.in_(ids)))
            cleanup.commit()


# --- Interrupted jobs ------------------------------------------------------------------------


@pytest.mark.usefixtures("worker_mode")
def test_jobs_left_running_are_marked_failed_on_worker_start(db_session):
    stale = JobService(db_session).enqueue("test_three_steps", {})
    fresh = JobService(db_session).enqueue("test_three_steps", {})
    for job, age in ((stale, timedelta(hours=1)), (fresh, timedelta(seconds=5))):
        job.status = JobStatus.RUNNING
        job.heartbeat_at = datetime.now(UTC) - age
        job.steps[0].status = StepStatus.RUNNING
    db_session.commit()

    failed = fail_stale_jobs(db_session, timedelta(minutes=10))

    assert [job.id for job in failed] == [stale.id]
    assert stale.status == JobStatus.FAILED and stale.error == INTERRUPTED
    assert stale.steps[0].status == StepStatus.FAILED
    assert stale.steps[0].message == INTERRUPTED
    assert fresh.status == JobStatus.RUNNING


@pytest.mark.usefixtures("worker_mode")
def test_the_worker_command_recovers_and_runs_once(db_session):
    job = JobService(db_session).enqueue("test_three_steps", {})

    exit_code = worker_module.main(["--once"], session_factory=lambda: nullcontext(db_session))

    db_session.refresh(job)
    assert exit_code == 0
    assert job.status == JobStatus.SUCCEEDED


# --- The demo job ----------------------------------------------------------------------------


def test_the_demo_job_fails_once_where_asked_then_succeeds_on_retry(db_session):
    service = JobService(db_session)

    job = service.enqueue("demo", {"seconds": 0, "fail_at": "work"})
    assert job.status == JobStatus.FAILED
    assert [s.status for s in job.steps] == [
        StepStatus.SUCCEEDED,
        StepStatus.FAILED,
        StepStatus.PENDING,
    ]

    job = service.retry(job.id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.steps[2].message == "finish: finished after 0 s"


# --- Log parsing as a job --------------------------------------------------------------------


@pytest.mark.usefixtures("worker_mode")
def test_an_upload_is_parsed_by_the_worker(api, db_session):  # noqa: F811
    incident_id = create_incident(api)

    body = upload(api, incident_id, "checkout.log", LOG).json()

    assert body["status"] == LogFileStatus.UPLOADED  # answered before parsing
    [job] = api.get("/api/jobs", params={"incident_id": incident_id}).json()
    assert (job["type"], job["status"]) == ("parse_log_file", "queued")

    run_worker_once(db_session)

    [parsed] = api.get(f"/api/incidents/{incident_id}/logs").json()
    assert (parsed["status"], parsed["entry_count"]) == ("parsed", 5)
    done = api.get(f"/api/jobs/{job['id']}").json()
    assert done["status"] == "succeeded"
    assert done["steps"][0]["message"] == "Parsed 5 entries (text format)."
    assert len(api.get(f"/api/incidents/{incident_id}/error-groups").json()) == 1


# --- API -------------------------------------------------------------------------------------


@pytest.mark.usefixtures("worker_mode")
def test_get_a_job_with_its_steps(api, db_session):  # noqa: F811
    job = JobService(db_session).enqueue("test_three_steps", {"secret": "not shown"})

    body = api.get(f"/api/jobs/{job.id}").json()

    assert body["status"] == "queued"
    assert [s["name"] for s in body["steps"]] == ["first", "check", "last"]
    assert "payload" not in body and "result" not in body


def test_unknown_job_is_404(api):  # noqa: F811
    assert api.get("/api/jobs/999999").status_code == 404


def test_retry_through_the_api(api, db_session):  # noqa: F811
    job = JobService(db_session).enqueue("test_three_steps", {"fail": True})

    response = api.post(f"/api/jobs/{job.id}/retry")

    assert response.status_code == 202
    assert response.json()["status"] == "succeeded"  # inline: ran at once
    again = api.post(f"/api/jobs/{job.id}/retry")
    assert again.status_code == 409
    assert "Only failed jobs" in again.json()["detail"]
