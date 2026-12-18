"""Observability (OPS-91): request IDs, log format, /api/metrics, Langfuse tracing."""

import base64
import json
import logging
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai import tracing
from app.ai.providers import LLMRateLimited, Message, MockProvider, StructuredRequest
from app.api.middleware import HEADER, route_of
from app.core.config import Settings, get_settings
from app.core.logging import JsonFormatter, RequestIdFilter, configure_logging
from app.core.metrics import REQUESTS
from app.core.request_context import current_request_id, using_request_id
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
        ours = [h for h in root.handlers if getattr(h, "_opspilot_handler", False)]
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
    assert Settings.model_fields["langfuse_enabled"].default is False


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
    assert "# TYPE opspilot_http_requests_total counter" in body
    assert (
        'opspilot_http_requests_total{method="GET",route="/api/incidents/{incident_id}",'
        'status="404"} 1' in body
    )
    assert 'route="/api/incidents/999999"' not in body  # templates, not raw paths
    assert "# TYPE opspilot_http_request_duration_seconds histogram" in body
    assert "opspilot_job_queue_length " in body
    assert "# TYPE opspilot_llm_calls_total counter" in body
    assert 'opspilot_info{version="' in body
    assert body.endswith("\n")


@pytest.mark.usefixtures("require_database")
def test_metrics_count_jobs_and_llm_calls(client, db_session):
    incident = make_incident()
    job = Job(type="demo", payload={})
    db_session.add_all([incident, job])
    db_session.flush()
    service = LlmService(db_session, MockProvider(), prices={})
    service.generate_structured(
        StructuredRequest([Message("user", "hi")], {"type": "object"}, "x"),
        CallContext(purpose="rca"),
    )

    body = client.get("/api/metrics").text

    assert 'opspilot_jobs{type="demo",status="queued"} 1' in body
    assert 'opspilot_llm_calls_total{provider="mock",model="mock-rca-1",status="ok"} 1' in body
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
    assert good.status_code == 200 and "opspilot_info" in good.text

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


# --- Langfuse ---------------------------------------------------------------------------------

LANGFUSE = {
    "langfuse_enabled": True,
    "langfuse_host": "http://langfuse.example.test/",
    "langfuse_public_key": "pk-lf-test",
    "langfuse_secret_key": SecretStr("sk-lf-test"),
}
# Something the redactor removes: it must never reach Langfuse.
SECRET_EMAIL = "jordan.fictional@example.com"


class FakeLangfuse:
    def __init__(self, status: int = 207, error: Exception | None = None) -> None:
        self.status, self.error = status, error
        self.requests: list = []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        if self.error:
            raise self.error
        return self.status

    def batches(self) -> list[list[dict]]:
        return [json.loads(request.data)["batch"] for request, _ in self.requests]


@pytest.fixture
def langfuse_settings() -> Settings:
    return get_settings().model_copy(update=LANGFUSE)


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
            Message("system", "You are an SRE assistant."),
            Message("user", f"Evidence EV-LOG-1:2 mailed to {SECRET_EMAIL}"),
        ],
        {"type": "object"},
        "rca",
    )


def test_langfuse_is_off_by_default():
    assert tracing.make_tracer(get_settings()) is None


def test_langfuse_needs_host_and_keys(langfuse_settings):
    assert tracing.make_tracer(langfuse_settings) is not None
    assert tracing.make_tracer(langfuse_settings.model_copy(update={"langfuse_host": None})) is None
    assert tracing.make_tracer(
        langfuse_settings.model_copy(update={"langfuse_enabled": False})
    ) is (None)


@pytest.mark.usefixtures("require_database")
def test_each_investigation_is_one_trace_of_redacted_generations(
    db_session, investigation, langfuse_settings
):
    fake = FakeLangfuse()
    tracer = tracing.LangfuseTracer(langfuse_settings, fake)
    service = LlmService(db_session, MockProvider(), prices={}, tracer=tracer)
    context = CallContext("rca", "rca-v1", investigation.id, investigation.job_id)

    with using_request_id("trace-req-1"):
        service.generate_structured(_request(), context)
        service.generate_structured(_request(), replace(context, purpose="second_pass"))

    assert len(fake.requests) == 2
    request, timeout = fake.requests[0]
    assert request.full_url == "http://langfuse.example.test/api/public/ingestion"
    assert request.get_method() == "POST"
    assert (
        request.get_header("Authorization")
        == "Basic " + base64.b64encode(b"pk-lf-test:sk-lf-test").decode()
    )
    assert timeout == langfuse_settings.langfuse_timeout_seconds

    trace_ids = set()
    for batch in fake.batches():
        trace, generation = batch
        assert trace["type"] == "trace-create" and generation["type"] == "generation-create"
        trace_ids |= {trace["body"]["id"], generation["body"]["traceId"]}
        body = generation["body"]
        assert body["model"] == "mock-rca-1"
        assert body["usage"]["unit"] == "TOKENS" and body["usage"]["input"] > 0
        assert body["metadata"]["request_id"] == "trace-req-1"
        assert body["metadata"]["investigation_id"] == investigation.id
        assert body["level"] == "DEFAULT"
        assert "EV-LOG-1:2" in body["input"][1]["content"]
    assert trace_ids == {f"opspilot-investigation-{investigation.id}"}  # one trace
    assert [b[1]["body"]["name"] for b in fake.batches()] == ["rca", "second_pass"]
    everything = json.dumps(fake.batches())
    assert SECRET_EMAIL not in everything  # redacted before it left


@pytest.mark.usefixtures("require_database")
def test_a_failed_call_is_traced_as_an_error(db_session, investigation, langfuse_settings):
    class Failing:
        name, model = "api.example.test", "test-model"

        def generate_structured(self, request):
            raise LLMRateLimited("rate limit reached (HTTP 429).")

    fake = FakeLangfuse()
    service = LlmService(
        db_session, Failing(), prices={}, tracer=tracing.LangfuseTracer(langfuse_settings, fake)
    )
    with pytest.raises(LLMRateLimited):
        service.generate_structured(
            _request(), CallContext("rca", investigation_id=investigation.id)
        )

    [[_, generation]] = fake.batches()
    assert generation["body"]["level"] == "ERROR"
    assert "rate_limited" in generation["body"]["statusMessage"]
    assert generation["body"]["output"] is None


@pytest.mark.usefixtures("require_database")
@pytest.mark.parametrize(
    "fake", [FakeLangfuse(error=TimeoutError()), FakeLangfuse(error=OSError()), FakeLangfuse(500)]
)
def test_a_broken_langfuse_never_breaks_the_call(
    db_session, investigation, langfuse_settings, fake, caplog
):
    service = LlmService(
        db_session,
        MockProvider(),
        prices={},
        tracer=tracing.LangfuseTracer(langfuse_settings, fake),
    )
    with caplog.at_level(logging.WARNING, logger="app.ai.tracing"):
        response = service.generate_structured(
            _request(), CallContext("rca", investigation_id=investigation.id)
        )

    assert response.text  # the answer still came back
    assert len(fake.requests) == 1
    assert "Langfuse trace not" in caplog.text
    assert "sk-lf-test" not in caplog.text


@pytest.mark.usefixtures("require_database")
def test_calls_outside_an_investigation_are_not_traced(db_session, langfuse_settings):
    fake = FakeLangfuse()
    service = LlmService(
        db_session,
        MockProvider(),
        prices={},
        tracer=tracing.LangfuseTracer(langfuse_settings, fake),
    )
    service.generate_structured(_request(), CallContext("connection_check"))
    assert fake.requests == []


@pytest.mark.usefixtures("require_database")
def test_with_langfuse_off_nothing_is_sent(db_session, investigation, monkeypatch):
    fake = FakeLangfuse()
    monkeypatch.setattr(tracing, "sender", fake)
    service = LlmService(db_session, MockProvider(), prices={})
    service.generate_structured(_request(), CallContext("rca", investigation_id=investigation.id))
    assert fake.requests == []

    for key, value in LANGFUSE.items():  # switched on through the settings: sent
        monkeypatch.setattr(get_settings(), key, value)
    service.generate_structured(_request(), CallContext("rca", investigation_id=investigation.id))
    assert len(fake.requests) == 1
