"""The investigation as a LangGraph workflow (IIAPP-5, ADR 0025): retries that
continue at the failed step, the limits (steps, time, tokens), the checkpoint
cleaned up after a finished run, and the Postgres checkpointer surviving a
"restart" while an investigation waits for the engineer.

The behaviour v1 already had (skipping rules, second pass, pause-and-ask) is
tested, unchanged, in test_investigations, test_adaptive_investigation,
test_second_pass_investigation and test_pause_and_resume.
"""

import pytest
from sqlalchemy import select

from app.ai.errors import LLMUnavailable
from app.ai.llm import StructuredRequest
from app.core.config import get_settings
from app.jobs.types import investigation as investigation_job
from app.models.job import Job
from app.models.llm_call import LlmCall
from app.workflows import checkpointer as checkpointer_module
from app.workflows.graph_runner import thread_id
from tests.test_investigations import incident_with_logs, scripted, start  # noqa: F401
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)
from tests.test_second_pass_investigation import incident_with_pool_log, weak_answer

pytestmark = pytest.mark.usefixtures("require_database")

# An edge proxy blaming order-api, whose logs aren't uploaded: a gap, so the
# investigation stops to ask.
PROXY_LOG = b"".join(
    b"2026-12-03 08:1%d:16,031 ERROR [exec-5] c.a.edge.UpstreamProxy - upstream order-api "
    b"prematurely closed connection while reading response header, returned 502\n" % n
    for n in range(6)
)


def statuses(body: dict) -> dict[str, str]:
    return {s["name"]: s["status"] for s in body["steps"]}


def message(body: dict, name: str) -> str:
    return next(s["message"] for s in body["steps"] if s["name"] == name)


def checkpoint(job_id: int):
    config = {"configurable": {"thread_id": f"job-{job_id}"}}
    return checkpointer_module.get_checkpointer().get_tuple(config)


def test_a_retry_continues_at_the_failed_step(api, db_session, scripted):  # noqa: F811
    def rate_limited(request: StructuredRequest) -> str:
        raise LLMUnavailable("429: rate limited")

    scripted(rate_limited)
    body = start(api, incident_with_logs(api)).json()

    assert body["status"] == "failed" and "rate limited" in body["error"]
    assert statuses(body)["analyse"] == "failed"
    assert checkpoint(body["job_id"]) is not None  # kept, to continue from
    started = {s["name"]: s["started_at"] for s in body["steps"]}

    retried = api.post(f"/api/jobs/{body['job_id']}/retry").json()

    assert retried["status"] == "succeeded", retried["error"]
    again = {s["name"]: s["started_at"] for s in retried["steps"]}
    for done in ("collect", "check_evidence", "preprocess"):
        assert again[done] == started[done]  # not run again: the checkpoint had them
    assert again["analyse"] != started["analyse"]
    assert checkpoint(body["job_id"]) is None  # finished: the job rows keep the record


def test_no_model_call_once_the_token_budget_is_used_up(
    api,  # noqa: F811
    db_session,
    monkeypatch,
):
    monkeypatch.setattr(investigation_job, "tokens_used", lambda *_: 50_000)

    body = start(api, incident_with_logs(api)).json()

    assert body["status"] == "failed"
    assert "Token budget used up before the analysis call: 50,000 of 50,000" in body["error"]
    assert db_session.scalars(select(LlmCall)).all() == []


def test_a_weak_report_skips_the_second_pass_that_wouldnt_fit_the_budget(
    api,  # noqa: F811
    scripted,  # noqa: F811
    monkeypatch,
):
    incident_id, file_id = incident_with_pool_log(api)
    scripted(weak_answer(file_id))
    monkeypatch.setattr(investigation_job, "tokens_used", lambda *_: 30_000)

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert statuses(body)["refine_retrieve"] == statuses(body)["refine_analyse"] == "skipped"
    assert "wouldn't fit the token budget (30,000 of 50,000" in message(body, "refine_retrieve")


def test_too_many_steps_or_too_long_stops_the_investigation(api, monkeypatch):  # noqa: F811
    incident_id = incident_with_logs(api)
    monkeypatch.setattr(get_settings(), "investigation_max_steps", 4)
    body = start(api, incident_id).json()
    assert body["status"] == "failed"
    assert "Stopped after 4 steps (INVESTIGATION_MAX_STEPS)" in body["error"]

    monkeypatch.setattr(get_settings(), "investigation_max_steps", 25)
    monkeypatch.setattr(get_settings(), "investigation_timeout_seconds", 0)
    body = start(api, incident_id).json()
    assert body["status"] == "failed"
    assert "ran longer than 0 seconds (INVESTIGATION_TIMEOUT_SECONDS)" in body["error"]
    assert statuses(body)["collect"] == "failed"


def test_the_graph_has_the_v1_steps_and_branches():
    graph = investigation_job.build_graph(lambda name, run, skip: run).compile()
    edges = {(edge.source, edge.target) for edge in graph.get_graph().edges}

    assert ("check_evidence", "report") in edges  # nothing to analyse: no model call
    assert ("validate", "refine_retrieve") in edges and ("validate", "report") in edges
    assert ("refine_analyse", "report") in edges
    names = [name for name, _, _ in investigation_job.STEPS]
    assert [n for n in graph.get_graph().nodes if not n.startswith("__")] == names


@pytest.fixture(scope="module")
def checkpoint_tables():
    """Create the checkpoint tables before any test transaction is open: the
    library builds an index CONCURRENTLY, which waits for open transactions."""
    settings = get_settings()
    before = settings.investigation_checkpointer
    settings.investigation_checkpointer = "postgres"
    checkpointer_module.get_checkpointer.cache_clear()
    try:
        checkpointer_module.prepare_checkpointer()
        checkpointer_module.get_checkpointer().conn.close()  # type: ignore[attr-defined]
    finally:
        settings.investigation_checkpointer = before
        checkpointer_module.get_checkpointer.cache_clear()


@pytest.fixture
def postgres_checkpoints(checkpoint_tables, monkeypatch):
    """The real Postgres checkpointer, in the test database."""
    monkeypatch.setattr(get_settings(), "investigation_checkpointer", "postgres")
    checkpointer_module.get_checkpointer.cache_clear()
    yield
    checkpointer_module.get_checkpointer().conn.close()  # type: ignore[attr-defined]
    checkpointer_module.get_checkpointer.cache_clear()


@pytest.mark.usefixtures("postgres_checkpoints")
def test_a_waiting_investigation_continues_after_a_restart(api, db_session):  # noqa: F811
    incident_id = create_incident(api, "Order history returns 502")
    assert upload(api, incident_id, "edge-proxy.log", PROXY_LOG).status_code == 201

    body = start(api, incident_id).json()
    assert body["status"] == "waiting"
    job = db_session.get(Job, body["job_id"])
    assert checkpoint(job.id) is not None  # in Postgres

    # A restart: a new process has a new checkpointer (and connection pool).
    checkpointer_module.get_checkpointer().conn.close()  # type: ignore[attr-defined]
    checkpointer_module.get_checkpointer.cache_clear()

    answered = api.post(
        f"/api/investigations/{body['id']}/answer", json={"option": "continue"}
    ).json()

    assert answered["status"] == "succeeded", answered.get("error")
    assert message(answered, "ask_engineer").startswith(
        "local-engineer answered: continue without it"
    )
    assert statuses(answered)["collect"] == "succeeded"
    assert checkpoint(job.id) is None
    assert thread_id(job) == f"job-{job.id}"
