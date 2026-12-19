"""Jobs that stop to ask a person, and resume (OPS-64; IIAPP-5, ADR 0025).

First the job system itself, with a small LangGraph job type whose middle
step asks with `interrupt`; then the investigation, which asks the engineer
when the evidence check finds gaps.
"""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import RequestRejected
from app.jobs import worker as worker_module
from app.jobs.registry import JobStepDef, JobType, register
from app.jobs.runner import fail_stale_jobs
from app.models.audit_event import AuditEvent
from app.models.job import Job, JobStatus, StepStatus
from app.models.llm_call import LlmCall
from app.services.job_service import TIMEOUT_ACTOR, JobService
from app.workflows.graph_runner import WorkflowState, run_graph_job
from tests.test_investigations import LOG, scripted, start  # noqa: F401  (fixture)
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")

# An edge proxy blaming order-api, whose logs aren't uploaded: a gap. (Not
# imported from test_adaptive_investigation: importing a test module twice
# registers its test job type twice.)
PROXY_LOG = b"".join(
    b"2026-12-03 08:1%d:16,031 ERROR [exec-5] c.a.edge.UpstreamProxy - upstream order-api "
    b"prematurely closed connection while reading response header, returned 502\n" % n
    for n in range(6)
)

# --- the job system ----------------------------------------------------------------------

RUNS: list[str] = []


def _first(context):
    RUNS.append("first")
    context.state["first"] = "done"
    return "first done"


def _ask(context):
    RUNS.append("ask")
    given = interrupt(
        {
            "step": context.step.name,
            "question": "Use the cache?",
            "options": [{"id": "yes", "label": "Yes, use it"}, {"id": "no", "label": "No"}],
            "default": "no",
            "timeout_minutes": 30,
        }
    )
    context.state["answers"] = {context.step.name: given}
    return f"answered {given['option']}"


def _last(context):
    RUNS.append("last")
    assert context.state["first"] == "done"  # earlier results survive the wait
    return "last done"


STEPS = (("first", _first), ("ask", _ask), ("last", _last))


def _graph(node):
    graph = StateGraph(WorkflowState)
    for name, run in STEPS:
        graph.add_node(name, node(name, run, None))
    graph.add_edge(START, "first")
    graph.add_edge("first", "ask")
    graph.add_edge("ask", "last")
    graph.add_edge("last", END)
    return graph


register(
    JobType(
        "test_asking",
        tuple(JobStepDef(name, run) for name, run in STEPS),
        run=lambda session, job: run_graph_job(session, job, _graph, lambda *_: "unused"),
    )
)


@pytest.fixture(autouse=True)
def reset_runs():
    RUNS.clear()


def events(db_session, action: str) -> list[AuditEvent]:
    return list(db_session.scalars(select(AuditEvent).where(AuditEvent.action == action)))


def test_a_step_can_stop_the_job_to_ask(db_session):
    job = JobService(db_session).enqueue("test_asking", {})

    assert job.status == JobStatus.WAITING
    assert [s.status for s in job.steps] == [
        StepStatus.SUCCEEDED,
        StepStatus.WAITING,
        StepStatus.PENDING,
    ]
    assert job.steps[1].message == "Waiting for an answer: Use the cache?"
    question = job.question
    assert question["step"] == "ask" and question["default"] == "no"
    assert question["options"] == [
        {"id": "yes", "label": "Yes, use it"},
        {"id": "no", "label": "No"},
    ]
    asked = datetime.fromisoformat(question["asked_at"])
    assert datetime.fromisoformat(question["deadline"]) - asked == timedelta(minutes=30)
    assert RUNS == ["first", "ask"]
    [waiting] = events(db_session, "job.waiting")
    assert waiting.entity_id == str(job.id) and waiting.after["question"] == "Use the cache?"


def test_an_answer_resumes_at_the_step_that_asked(db_session):
    service = JobService(db_session)
    job = service.enqueue("test_asking", {})
    RUNS.clear()

    job = service.answer(job.id, "yes")

    assert job.status == JobStatus.SUCCEEDED, job.error
    assert RUNS == ["ask", "last"]  # "first" isn't run again
    assert job.steps[1].message == "answered yes"
    assert job.question is None
    answer = job.result["answers"]["ask"]
    assert (answer["option"], answer["timed_out"]) == ("yes", False)
    [answered] = events(db_session, "job.answered")
    assert answered.after == {"status": "queued", "step": "ask", "answer": "yes"}


def test_only_a_listed_answer_for_a_waiting_job(db_session):
    service = JobService(db_session)
    job = service.enqueue("test_asking", {})
    with pytest.raises(RequestRejected) as wrong:
        service.answer(job.id, "maybe")
    assert wrong.value.status_code == 422 and "yes, no" in wrong.value.message
    service.answer(job.id, "no")
    with pytest.raises(RequestRejected) as again:
        service.answer(job.id, "yes")
    assert again.value.status_code == 409


def test_a_waiting_job_survives_a_restart(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "job_execution", "worker")
    service = JobService(db_session)
    job = service.enqueue("test_asking", {})
    worker = worker_module.Worker(session_factory=lambda: nullcontext(db_session))
    assert worker.run_until_empty() == 1
    assert job.status == JobStatus.WAITING

    # A worker starting up fails "running" jobs with no heartbeat: not waiting ones.
    assert fail_stale_jobs(db_session, timedelta(0)) == []
    restarted = worker_module.Worker(session_factory=lambda: nullcontext(db_session))
    assert restarted.recover() == 0
    assert restarted.run_until_empty() == 0  # nothing to do while it waits
    assert db_session.get(Job, job.id).status == JobStatus.WAITING

    service.answer(job.id, "yes")
    assert db_session.get(Job, job.id).status == JobStatus.QUEUED
    assert restarted.run_until_empty() == 1
    assert db_session.get(Job, job.id).status == JobStatus.SUCCEEDED


def test_nobody_answering_in_time_means_the_default(db_session):
    service = JobService(db_session)
    job = service.enqueue("test_asking", {})
    deadline = datetime.fromisoformat(job.question["deadline"])

    assert service.expire_questions(deadline - timedelta(seconds=1)) == []
    [expired] = service.expire_questions(deadline)

    assert expired.id == job.id and expired.status == JobStatus.SUCCEEDED
    assert expired.steps[1].message == "answered no"
    answer = expired.result["answers"]["ask"]
    assert answer["timed_out"] is True and answer["by"] == TIMEOUT_ACTOR
    [event] = events(db_session, "job.timed_out")
    assert event.actor == TIMEOUT_ACTOR


def test_the_worker_expires_questions(db_session):
    job = JobService(db_session).enqueue("test_asking", {})
    job.question = {**job.question, "deadline": datetime(2020, 1, 1, tzinfo=UTC).isoformat()}
    db_session.commit()

    worker = worker_module.Worker(session_factory=lambda: nullcontext(db_session))
    assert worker.expire_questions() == 1
    assert db_session.get(Job, job.id).status == JobStatus.SUCCEEDED


def test_a_failing_question_check_does_not_stop_the_worker():
    broken = worker_module.Worker(session_factory=lambda: nullcontext(None))
    assert broken.expire_questions() == 0  # logged, not raised


# --- the investigation asks the engineer ---------------------------------------------------


def statuses(body: dict) -> dict[str, str]:
    return {s["name"]: s["status"] for s in body["steps"]}


def message(body: dict, name: str) -> str:
    return next(s["message"] for s in body["steps"] if s["name"] == name)


def incident_with_a_gap(api) -> int:  # noqa: F811
    incident_id = create_incident(api, "Order history returns 502")
    assert upload(api, incident_id, "edge-proxy.log", PROXY_LOG).status_code == 201
    return incident_id


def test_gaps_make_the_investigation_ask_first(api, db_session, scripted):  # noqa: F811
    provider = scripted()
    incident_id = incident_with_a_gap(api)

    response = start(api, incident_id)

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "waiting"
    steps = statuses(body)
    assert steps["ask_engineer"] == "waiting"
    assert steps["analyse"] == "pending" and steps["report"] == "pending"
    question = body["question"]
    assert question["step"] == "ask_engineer"
    assert "No logs from order-api" in question["question"]
    assert [o["id"] for o in question["options"]] == ["uploaded", "continue"]
    assert question["default"] == "continue"
    assert provider.requests == []  # nothing sent to a model while it waits
    assert body["report"] is None
    # Listed with its question; a second investigation must wait for this one.
    listed = api.get(f"/api/incidents/{incident_id}/investigations").json()
    assert listed[0]["question"]["step"] == "ask_engineer"
    again = start(api, incident_id)
    assert again.status_code == 409 and "waiting for an answer" in again.json()["detail"]


def test_continue_without_finishes_the_analysis(api, db_session):  # noqa: F811
    body = start(api, incident_with_a_gap(api)).json()

    answered = api.post(f"/api/investigations/{body['id']}/answer", json={"option": "continue"})

    assert answered.status_code == 200
    result = answered.json()
    assert result["status"] == "succeeded", result["error"]
    assert result["question"] is None
    assert message(result, "ask_engineer").startswith(
        "local-engineer answered: continue without it. Analysing with these gaps: No logs from "
        "order-api"
    )
    assert result["report"]["content"]["suspected_causes"]
    assert result["evidence_check"]["gaps"][0]["kind"] == "service_without_logs"
    [event] = events(db_session, "investigation.answered")
    assert event.entity_id == str(body["id"])
    assert event.after == {"incident_id": body["incident_id"], "answer": "continue"}
    assert len(events(db_session, "job.answered")) == 1
    # The answer is in the incident's History.
    history = api.get(f"/api/incidents/{body['incident_id']}/audit").json()
    assert "investigation.answered" in [e["action"] for e in history]


def test_uploading_the_missing_logs_and_answering_checks_again(api):  # noqa: F811
    incident_id = incident_with_a_gap(api)
    body = start(api, incident_id).json()
    order_api = b"2026-12-03 08:10:15 ERROR OrderService - connection pool exhausted\n"
    assert upload(api, incident_id, "order-api.log", order_api).status_code == 201

    result = api.post(
        f"/api/investigations/{body['id']}/answer", json={"option": "uploaded"}
    ).json()

    assert result["status"] == "succeeded", result["error"]
    assert "more evidence was uploaded. Checked again. Evidence: enough." in message(
        result, "ask_engineer"
    )
    assert result["evidence_check"]["level"] == "enough"
    assert result["evidence_check"]["parsed_files"] == 2


def test_no_question_without_gaps_or_when_turned_off(api, monkeypatch):  # noqa: F811
    enough = create_incident(api)
    assert upload(api, enough, "payments.log", LOG).status_code == 201
    assert message(start(api, enough).json(), "ask_engineer") == (
        "Skipped: the evidence check found no gaps to ask about."
    )
    nothing = start(api, create_incident(api)).json()
    assert message(nothing, "ask_engineer").startswith("Skipped: there are no parsed logs")

    monkeypatch.setattr(get_settings(), "investigation_ask_engineer", False)
    off = start(api, incident_with_a_gap(api)).json()
    assert off["status"] == "succeeded"
    assert "INVESTIGATION_ASK_ENGINEER=false" in message(off, "ask_engineer")


def test_an_unanswered_question_times_out_when_read(api, db_session):  # noqa: F811
    body = start(api, incident_with_a_gap(api)).json()
    job = db_session.get(Job, body["job_id"])
    job.question = {**job.question, "deadline": datetime(2020, 1, 1, tzinfo=UTC).isoformat()}
    db_session.commit()

    # Reading it gives the default answer, even with no worker running.
    result = api.get(f"/api/investigations/{body['id']}").json()

    assert result["status"] == "succeeded", result["error"]
    assert message(result, "ask_engineer").startswith(
        "Nobody answered in time: continue without it."
    )
    assert len(db_session.scalars(select(LlmCall)).all()) == 1


def test_answer_errors(api):  # noqa: F811
    done = start(api, create_incident(api)).json()
    not_waiting = api.post(f"/api/investigations/{done['id']}/answer", json={"option": "continue"})
    assert not_waiting.status_code == 409
    waiting = start(api, incident_with_a_gap(api)).json()
    wrong = api.post(f"/api/investigations/{waiting['id']}/answer", json={"option": "later"})
    assert wrong.status_code == 422 and "uploaded, continue" in wrong.json()["detail"]
    assert api.post("/api/investigations/999999/answer", json={"option": "x"}).status_code == 404
    assert api.post(f"/api/investigations/{waiting['id']}/answer", json={}).status_code == 422
