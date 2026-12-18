"""The investigation adapts to its evidence (OPS-62, ADR 0014).

Jobs run inline (conftest). The LLM is the offline mock, or a scripted one.
"""

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.jobs.registry import JobStepDef, JobType, register
from app.models.job import StepStatus
from app.models.llm_call import LlmCall
from app.models.log_file import LogFile, LogFileStatus
from app.models.root_cause import RootCause
from app.services.job_service import JobService
from tests.test_investigations import LOG, scripted, start  # noqa: F401  (fixture)
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")

SKIPPED_WITHOUT_EVIDENCE = [
    "ask_engineer",
    "search_knowledge",
    "similar_incidents",
    "external_tools",
    "preprocess",
    "analyse",
    "validate",
    "refine_retrieve",
    "refine_analyse",
]
PROXY_LOG = b"".join(
    b"2026-12-03 08:1%d:16,031 ERROR [exec-5] c.a.edge.UpstreamProxy - upstream order-api "
    b"prematurely closed connection while reading response header, returned 502\n" % n
    for n in range(6)
)


@pytest.fixture
def no_questions(monkeypatch):
    """Thin evidence makes the investigation ask first (OPS-64, tested in
    test_pause_and_resume.py); these tests are about what it does next."""
    monkeypatch.setattr(get_settings(), "investigation_ask_engineer", False)


def statuses(body: dict) -> dict[str, str]:
    return {s["name"]: s["status"] for s in body["steps"]}


def message(body: dict, name: str) -> str:
    return next(s["message"] for s in body["steps"] if s["name"] == name)


# --- nothing to analyse ----------------------------------------------------------------


def test_no_evidence_skips_the_ai_and_says_what_to_upload(api, db_session, scripted):  # noqa: F811
    provider = scripted()
    incident_id = create_incident(api, "Order page slow")

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    steps = statuses(body)
    assert [steps[name] for name in SKIPPED_WITHOUT_EVIDENCE] == ["skipped"] * 9
    assert message(body, "refine_analyse").startswith("Skipped: there are no parsed logs")
    assert steps["collect"] == steps["check_evidence"] == steps["report"] == "succeeded"
    assert message(body, "analyse").startswith("Skipped: there are no parsed logs")
    assert message(body, "check_evidence").startswith("Evidence: none.")

    # No model was called, nothing was recorded as an LLM call.
    assert provider.requests == []
    assert db_session.scalars(select(LlmCall)).all() == []
    assert (body["provider"], body["model"], body["evidence_hash"]) == (None, None, None)

    # The report says so, with no suspected causes, and the evidence check lists the gap.
    report = body["report"]
    assert (report["provider"], report["model"]) == ("opspilot", "evidence-check")
    assert report["content"]["summary"].startswith("Not enough evidence to analyse yet")
    assert report["content"]["suspected_causes"] == []
    assert report["citation_check"] is None
    assert db_session.scalars(select(RootCause)).all() == []
    check = body["evidence_check"]
    assert check["level"] == "none"
    assert [gap["kind"] for gap in check["gaps"]] == ["no_logs"]
    assert "Retail POS application" in check["gaps"][0]["how_to_get"]  # the affected system


@pytest.mark.usefixtures("no_questions")
def test_markers_alone_are_analysed(api, scripted):  # noqa: F811
    provider = scripted()
    incident_id = create_incident(api)
    marker = {"time": "2026-10-02T03:05:00Z", "kind": "deployment", "title": "Deployed v2.14"}
    assert api.post(f"/api/incidents/{incident_id}/markers", json=marker).status_code == 201

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert statuses(body)["analyse"] == "succeeded"
    assert len(provider.requests) == 1
    assert body["evidence_check"]["level"] == "thin"
    assert [gap["kind"] for gap in body["evidence_check"]["gaps"]] == ["no_logs"]


# --- gaps, analysis still runs ----------------------------------------------------------


@pytest.mark.usefixtures("no_questions")
def test_a_file_still_parsing_is_left_out_and_named(api, db_session):  # noqa: F811
    incident_id = create_incident(api)
    assert upload(api, incident_id, "payments.log", LOG).status_code == 201
    db_session.add(
        LogFile(
            incident_id=incident_id,
            original_name="big-dump.jsonl",
            storage_path=f"{incident_id}/not-parsed-yet.jsonl",
            size_bytes=10,
            sha256="0" * 64,
            content_type="application/octet-stream",
            status=LogFileStatus.UPLOADED,
        )
    )
    db_session.commit()

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert statuses(body)["analyse"] == "succeeded"
    check = body["evidence_check"]
    assert check["level"] == "thin" and check["pending_files"] == ["big-dump.jsonl"]
    assert "big-dump.jsonl" in check["gaps"][0]["description"]
    assert "1 still parsing" in message(body, "check_evidence")


@pytest.mark.usefixtures("no_questions")
def test_an_upstream_without_logs_is_reported(api):  # noqa: F811
    incident_id = create_incident(api, "Order history returns 502")
    assert upload(api, incident_id, "edge-proxy.log", PROXY_LOG).status_code == 201

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    gaps = body["evidence_check"]["gaps"]
    assert [gap["kind"] for gap in gaps] == ["service_without_logs"]
    assert gaps[0]["description"] == (
        "No logs from order-api, which 6 warning/error line(s) name as the upstream."
    )
    assert body["report"]["content"]["suspected_causes"]  # the analysis still ran


def test_enough_evidence_runs_every_step_as_before(api, scripted):  # noqa: F811
    provider = scripted()
    incident_id = create_incident(api)
    assert upload(api, incident_id, "payments.log", LOG).status_code == 201

    body = start(api, incident_id).json()

    assert body["evidence_check"]["level"] == "enough"
    assert body["evidence_check"]["gaps"] == []
    assert len(provider.requests) == 1
    assert statuses(body)["analyse"] == statuses(body)["validate"] == "succeeded"


def test_the_evidence_check_is_on_the_investigation_list(api):  # noqa: F811
    incident_id = create_incident(api)
    start(api, incident_id)

    listed = api.get(f"/api/incidents/{incident_id}/investigations").json()
    assert listed[0]["evidence_check"]["level"] == "none"


# --- the runner: should_run ---------------------------------------------------------------

RUNS: list[str] = []


def _record(name):
    def run(context):
        RUNS.append(name)
        return f"{name} done"

    return run


def _skip_unless_flag(context):
    context.state["checked"] = True
    return None if context.payload.get("flag") else "Skipped: no flag."


def _fail_once(context):
    RUNS.append("last")
    if context.job.attempts == 1:
        raise ValueError("boom")
    return "last done"


register(
    JobType(
        "test_skipping",
        (
            JobStepDef("first", _record("first")),
            JobStepDef("maybe", _record("maybe"), _skip_unless_flag),
            JobStepDef("last", _fail_once),
        ),
    )
)


@pytest.fixture(autouse=True)
def reset_runs():
    RUNS.clear()


def test_a_skipped_step_is_recorded_with_its_reason(db_session):
    job = JobService(db_session).enqueue("test_skipping", {})

    assert [s.status for s in job.steps] == [
        StepStatus.SUCCEEDED,
        StepStatus.SKIPPED,
        StepStatus.FAILED,
    ]
    assert job.steps[1].message == "Skipped: no flag."
    assert job.steps[1].finished_at is not None
    assert job.result["checked"] is True  # the check's state was saved
    assert RUNS == ["first", "last"]


def test_a_retry_doesnt_run_or_recheck_skipped_steps(db_session):
    service = JobService(db_session)
    job = service.enqueue("test_skipping", {})
    RUNS.clear()

    job = service.retry(job.id)

    assert RUNS == ["last"]
    assert [s.status for s in job.steps] == [
        StepStatus.SUCCEEDED,
        StepStatus.SKIPPED,
        StepStatus.SUCCEEDED,
    ]


def test_a_step_runs_when_its_check_says_so(db_session):
    job = JobService(db_session).enqueue("test_skipping", {"flag": True})

    assert job.steps[1].status == StepStatus.SUCCEEDED
    assert job.steps[1].message == "maybe done"
    assert RUNS == ["first", "maybe", "last"]
