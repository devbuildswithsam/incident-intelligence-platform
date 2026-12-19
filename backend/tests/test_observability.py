"""Observability (OPS-91, IIAPP-2): request IDs, log format, /api/metrics, LangSmith tracing."""

import json
import logging

import langsmith
import pytest
import requests
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, SystemMessage
from langsmith.run_helpers import get_tracing_context
from pydantic import SecretStr

from app.ai.llm import LLMResponse, MockLlm, StructuredRequest
from app.ai.llm import tracing as llm_tracing
from app.ai.rca_schema import RcaReport
from app.api.middleware import HEADER, route_of
from app.core.config import Settings, get_settings
from app.core.logging import JsonFormatter, RequestIdFilter, configure_logging
from app.core.metrics import REQUESTS
from app.core.request_context import acting_as, current_request_id, using_request_id
from app.jobs.registry import JobStepDef, JobType, register
from app.main import create_app
from app.models.incident import Incident
from app.models.investigation import Investigation
from app.models.job import Job
from app.models.user import Role
from app.services.auth_service import AuthService
from app.services.job_service import JobService
from app.services.llm_service import CallContext, LlmService
from tests.test_auth import PASSWORD, auth_on, sign_in  # noqa: F401  (fixture)
from tests.test_incident_model import make_incident

# --- Request IDs ------------------------------------------------------------------------------


def test_every_response_carries_a_request_id(client):
    first = client.get("/api/health").headers[HEADER]
    second = client.get("/api/health").headers[HEADER]
    assert len(first) == 16 and first != second


def test_a_safe_request_id_from_the_caller_is_kept(client):
    assert client.get("/api/health", headers={HEADER: "abc-123.x_y"}).headers[HEADER] == (
        "abc-123.x_y"
    )


@pytest.mark.parametrize("unsafe", ["a b", "x" * 65, "<script>", "id;drop", "a/b", ""])
def test_an_unsafe_request_id_is_replaced(client, unsafe):
    answered = client.get("/api/health", headers={HEADER: unsafe}).headers[HEADER]
    assert answered != unsafe and len(answered) == 16


def test_a_crash_answers_json_with_the_request_id(caplog):
    app = create_app()

    @app.get("/api/test-crash")
    def crash():
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR, logger="app.requests"):
        response = TestClient(app).get("/api/test-crash", headers={HEADER: "crash-1"})

    assert response.status_code == 500
    assert response.headers[HEADER] == "crash-1"
    assert response.json() == {
        "detail": "Internal server error. Quote this request ID when you report it.",
        "request_id": "crash-1",
    }
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.exc_info and "boom" in str(record.exc_info[1])
    assert RequestIdFilter().filter(record) and record.request_id == "crash-1"


def test_each_request_is_logged_with_its_route_and_id(client, caplog):
    with caplog.at_level(logging.INFO, logger="app.requests"):
        client.get("/api/incidents/999999", headers={HEADER: "log-1"})

    [record] = [r for r in caplog.records if r.name == "app.requests"]
    RequestIdFilter().filter(record)
    assert record.getMessage().startswith("GET /api/incidents/999999 404 ")
    assert (record.route, record.status, record.request_id) == (
        "/api/incidents/{incident_id}",
        404,
        "log-1",
    )


def test_route_labels_are_templates():
    class Route:
        path = "/incidents/{incident_id}"

    assert route_of({"path": "/api/incidents/7", "route": Route()}) == (
        "/api/incidents/{incident_id}"
    )
    assert route_of({"path": "/nowhere"}) == "unmatched"


# --- Log format -------------------------------------------------------------------------------


def _record(message: str, **extra) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "app.test", "levelname": "INFO", "msg": message})
    record.__dict__.update(extra)
    return record


def test_json_logs_are_one_object_per_line_with_the_request_id():
    with using_request_id("req-42"):
        record = _record("hello %s", route="/api/x")
        record.args = ("world",)
        RequestIdFilter().filter(record)
        line = JsonFormatter().format(record)

    data = json.loads(line)
    assert "\n" not in line
    assert data["message"] == "hello world"
    assert (data["level"], data["logger"], data["request_id"]) == ("INFO", "app.test", "req-42")
    assert data["route"] == "/api/x"


def test_lines_outside_a_request_show_a_dash():
    record = _record("startup")
    RequestIdFilter().filter(record)
    assert record.request_id == "-"


def test_configure_logging_is_idempotent():
    root = logging.getLogger()
    before = list(root.handlers)
    level = root.level
    try:
        configure_logging("json", "WARNING")
        configure_logging("text", "INFO")
        ours = [h for h in root.handlers if getattr(h, "_incident_intel_handler", False)]
        assert len(ours) == 1
        assert not isinstance(ours[0].formatter, JsonFormatter)
    finally:
        for handler in list(root.handlers):
            if handler not in before:
                root.removeHandler(handler)
        root.setLevel(level)


def test_log_settings_have_safe_defaults():
    assert Settings.model_fields["log_format"].default == "text"
    assert Settings.model_fields["log_level"].default == "INFO"
    assert Settings.model_fields["langsmith_tracing"].default is False


# --- Jobs keep the request ID -----------------------------------------------------------------

SEEN: list[str | None] = []
register(
    JobType("test_request_id", (JobStepDef("look", lambda c: SEEN.append(current_request_id())),))
)


@pytest.mark.usefixtures("require_database")
def test_a_job_remembers_the_request_that_queued_it(db_session):
    SEEN.clear()
    with using_request_id("queue-7"):
        job = JobService(db_session).enqueue("test_request_id", {})

    assert job.request_id == "queue-7"
    assert SEEN == ["queue-7"]  # the step ran (inline) under the same ID


@pytest.mark.usefixtures("require_database")
def test_a_job_without_a_request_gets_its_own_id(db_session):
    SEEN.clear()
    job = JobService(db_session).enqueue("test_request_id", {})

    assert job.request_id is None
    assert [f"job-{job.id}"] == SEEN


# --- /api/metrics -----------------------------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_metrics_page_is_prometheus_text(client):
    REQUESTS.reset()
    client.get("/api/incidents/999999")
    client.get("/api/health")

    response = client.get("/api/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    body = response.text
    assert "# TYPE incident_intel_http_requests_total counter" in body
    assert (
        'incident_intel_http_requests_total{method="GET",route="/api/incidents/{incident_id}",'
        'status="404"} 1' in body
    )
    assert 'route="/api/incidents/999999"' not in body  # templates, not raw paths
    assert "# TYPE incident_intel_http_request_duration_seconds histogram" in body
    assert "incident_intel_job_queue_length " in body
    assert "# TYPE incident_intel_llm_calls_total counter" in body
    assert 'incident_intel_info{version="' in body
    assert body.endswith("\n")


@pytest.mark.usefixtures("require_database")
def test_metrics_count_jobs_and_llm_calls(client, db_session):
    incident = make_incident()
    job = Job(type="demo", payload={})
    db_session.add_all([incident, job])
    db_session.flush()
    service = LlmService(db_session, MockLlm(), prices={})
    service.generate_structured(
        StructuredRequest([HumanMessage("hi")], RcaReport), CallContext(purpose="rca")
    )

    body = client.get("/api/metrics").text

    assert 'incident_intel_jobs{type="demo",status="queued"} 1' in body
    assert (
        'incident_intel_llm_calls_total{provider="mock",model="mock-rca-1",status="ok"} 1' in body
    )
    assert 'kind="input"' in body and 'kind="output"' in body


@pytest.mark.usefixtures("require_database", "auth_on")
def test_with_sign_in_on_only_admins_and_the_scraper_read_metrics(client, db_session, monkeypatch):
    users = AuthService(db_session)
    users.create_user("admin@example.com", PASSWORD, Role.ADMIN)
    users.create_user("ana@example.com", PASSWORD, Role.ENGINEER)
    monkeypatch.setattr(get_settings(), "metrics_token", SecretStr("scrape-me-0123456789"))

    assert client.get("/api/metrics").status_code == 401
    bad = client.get("/api/metrics", headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401
    good = client.get("/api/metrics", headers={"Authorization": "Bearer scrape-me-0123456789"})
    assert good.status_code == 200 and "incident_intel_info" in good.text

    sign_in(client, "ana@example.com")
    assert client.get("/api/metrics").status_code == 403
    client.cookies.clear()
    sign_in(client, "admin@example.com")
    assert client.get("/api/metrics").status_code == 200


@pytest.mark.usefixtures("require_database", "auth_on")
def test_without_a_metrics_token_a_bearer_is_not_enough(client, db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "metrics_token", None)
    response = client.get("/api/metrics", headers={"Authorization": "Bearer anything"})
    assert response.status_code == 401


# --- LangSmith tracing (IIAPP-2) --------------------------------------------------------------

# Something the redactor removes: it must never reach LangSmith.
SECRET_EMAIL = "jordan.fictional@example.com"
LANGSMITH = {"langsmith_tracing": True, "langsmith_api_key": SecretStr("lsv2-test")}


class CapturedLangSmith:
    """A real LangSmith client whose HTTP calls are kept here instead of sent."""

    def __init__(self, fail: bool = False) -> None:
        self.bodies: list[bytes] = []
        self.fail = fail
        self.client = langsmith.Client(
            api_key="lsv2-test",
            api_url="http://langsmith.example.test",
            hide_inputs=llm_tracing.scrub,
            hide_outputs=llm_tracing.scrub,
            auto_batch_tracing=False,  # send each run at once, so the test can read it
        )
        self.client.session.request = self._request

    def _request(self, method, url, **kwargs):
        body = kwargs.get("data") or kwargs.get("json") or b""
        self.bodies.append(body if isinstance(body, bytes) else json.dumps(body).encode())
        if self.fail:
            raise ConnectionError("LangSmith is down")
        response = requests.Response()
        response.status_code, response._content = 200, b"{}"
        return response

    def sent(self) -> bytes:
        return b"\n".join(self.bodies)


@pytest.fixture
def langsmith_on(monkeypatch) -> CapturedLangSmith:
    """Tracing switched on through the settings, sent to a captured client."""
    captured = CapturedLangSmith()
    for key, value in LANGSMITH.items():
        monkeypatch.setattr(get_settings(), key, value)
    monkeypatch.setattr(llm_tracing, "_client", lambda *_: captured.client)
    return captured


@pytest.fixture
def investigation(db_session) -> Investigation:
    incident: Incident = make_incident()
    job = Job(type="demo", payload={})
    db_session.add_all([incident, job])
    db_session.flush()
    investigation = Investigation(
        incident_id=incident.id, job_id=job.id, created_by="test", prompt_version="rca-v1"
    )
    db_session.add(investigation)
    db_session.flush()
    return investigation


def _request() -> StructuredRequest:
    return StructuredRequest(
        [
            SystemMessage("You are an SRE assistant."),
            HumanMessage(f"Evidence EV-LOG-1:2 mailed to {SECRET_EMAIL}"),
        ],
        RcaReport,
    )


def test_langsmith_is_off_by_default():
    assert get_settings().langsmith_tracing is False
    assert not llm_tracing.tracing_enabled(Settings(_env_file=None, langsmith_tracing=True))


def test_off_means_off_even_with_langsmith_environment_variables(monkeypatch):
    # Our settings are the only switch: a stray LANGSMITH_TRACING=true does nothing.
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    with llm_tracing.langsmith_context(get_settings(), sample_key="x", tags=[], metadata={}):
        assert get_tracing_context()["enabled"] is False


@pytest.mark.parametrize(("rate", "expected"), [(0.0, False), (1.0, True)])
def test_sampling_all_or_nothing(rate, expected):
    assert all(llm_tracing.sampled(f"investigation-{n}", rate) is expected for n in range(50))


def test_sampling_keeps_an_investigations_calls_together():
    keys = [f"investigation-{n}" for n in range(2000)]
    first = [llm_tracing.sampled(key, 0.25) for key in keys]

    assert first == [llm_tracing.sampled(key, 0.25) for key in keys]  # same answer every time
    assert 0.2 < sum(first) / len(keys) < 0.3  # about a quarter


def test_scrub_redacts_messages_models_and_dataclasses():
    scrubbed = llm_tracing.scrub(
        {
            "input": [HumanMessage(f"to {SECRET_EMAIL}")],
            "output": LLMResponse(text=SECRET_EMAIL, provider="mock", model="m"),
        }
    )
    assert SECRET_EMAIL not in repr(scrubbed)
    assert "EMAIL" in scrubbed["input"][0].content


@pytest.mark.usefixtures("require_database")
def test_a_traced_call_carries_its_labels_and_only_redacted_text(
    db_session, investigation, langsmith_on
):
    service = LlmService(db_session, MockLlm(lambda request: f'{{"summary": "{SECRET_EMAIL}"}}'))
    with using_request_id("req-trace-1"):
        service.generate_structured(
            _request(),
            CallContext("rca", prompt_version="rca_v2", investigation_id=investigation.id),
        )

    sent = langsmith_on.sent()
    assert sent, "nothing was traced"
    assert SECRET_EMAIL.encode() not in sent  # neither the prompt nor the answer
    assert b"<EMAIL_1>" in sent
    for label in (b"purpose:rca", b"prompt:rca_v2", b"req-trace-1", b'"rca_report"'):
        assert label in sent


@pytest.mark.usefixtures("require_database")
def test_the_trace_names_the_users_role_never_the_user(db_session, langsmith_on):
    AuthService(db_session).create_user("analyst@example.com", PASSWORD, Role.ENGINEER)

    with acting_as("analyst@example.com"):
        LlmService(db_session, MockLlm()).generate_structured(_request(), CallContext("kb_answer"))

    sent = langsmith_on.sent()
    assert b"role:engineer" in sent and b"analyst@example.com" not in sent


@pytest.mark.usefixtures("require_database")
def test_a_broken_langsmith_never_breaks_the_call(db_session, investigation, monkeypatch):
    broken = CapturedLangSmith(fail=True)
    for key, value in LANGSMITH.items():
        monkeypatch.setattr(get_settings(), key, value)
    monkeypatch.setattr(llm_tracing, "_client", lambda *_: broken.client)

    response = LlmService(db_session, MockLlm()).generate_structured(
        _request(), CallContext("rca", investigation_id=investigation.id)
    )

    assert "Mock analysis" in response.text
    assert broken.bodies  # it tried


@pytest.mark.usefixtures("require_database")
def test_an_unsampled_investigation_is_not_traced(
    db_session, investigation, langsmith_on, monkeypatch
):
    monkeypatch.setattr(get_settings(), "langsmith_tracing_sampling_rate", 0.0)

    LlmService(db_session, MockLlm()).generate_structured(
        _request(), CallContext("rca", investigation_id=investigation.id)
    )

    assert langsmith_on.bodies == []
