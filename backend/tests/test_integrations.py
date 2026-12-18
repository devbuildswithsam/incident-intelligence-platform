"""The integration framework (OPS-75, ADR 0016): modes, the HTTP helper, the
call log and System status.

The adapters themselves come with their stories (OPS-76 onwards). Here a fake
adapter is registered in `FACTORIES`, and the HTTP helper gets a fake
transport, so nothing talks to a real system.
"""

import json
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from app.core.config import McpServerSetting, Settings, get_settings
from app.integrations.adapters import registry
from app.integrations.adapters.base import Operation
from app.integrations.http import (
    HttpRequest,
    HttpResponse,
    IntegrationError,
    IntegrationUnavailable,
    request_json,
)
from app.models.audit_event import AuditEvent
from app.models.mcp_tool_call import McpCallStatus, McpToolCall
from app.services.integration_service import IntegrationService
from tests.test_log_upload import api, upload_dir  # noqa: F401  (fixtures)


class FakeAdapter:
    name = "grafana"
    mode = "mock"
    operations = (
        Operation("query_metrics", "Metrics of a service"),
        Operation("broken", "Always fails"),
        Operation("down", "Never answers"),
    )

    def __init__(self, settings: Settings, transport: Any) -> None:
        self.transport = transport

    def check(self) -> str:
        return "Fake Grafana, all good"

    def read(self, operation: str, arguments: dict[str, Any]) -> Any:
        if operation == "broken":
            raise IntegrationError("GET /api answered HTTP 500: contact ops@example.com", 500)
        if operation == "down":
            raise IntegrationUnavailable("grafana:3000 didn't answer: timed out")
        return {
            "service": arguments.get("service"),
            "note": "reported by jane.doe@example.com",
            "points": list(range(5)),
        }


class UnreachableAdapter(FakeAdapter):
    def check(self) -> str:
        raise IntegrationUnavailable("grafana:3000 didn't answer: refused")


@pytest.fixture
def fake_grafana(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "grafana_adapter", "mock")
    monkeypatch.setitem(registry.FACTORIES, "grafana", {"mock": FakeAdapter})
    return settings


# --- modes and settings (no database) ---------------------------------------------


def test_everything_is_off_by_default():
    settings = Settings(_env_file=None)
    for name in ("jira", "grafana", "crm"):
        assert registry.mode(name, settings) == "off"
        assert registry.get_adapter(name, settings) is None


def test_real_mode_lists_missing_settings_and_has_no_adapter(monkeypatch):
    settings = Settings(_env_file=None, jira_adapter="real", jira_url="https://x.example")
    monkeypatch.setitem(registry.FACTORIES, "jira", {"real": FakeAdapter})
    assert registry.missing_settings("jira", settings) == [
        "JIRA_EMAIL",
        "JIRA_API_TOKEN",
        "JIRA_PROJECTS",
    ]
    assert registry.get_adapter("jira", settings) is None
    complete = Settings(
        _env_file=None,
        jira_adapter="real",
        jira_url="https://x.example",
        jira_email="bot@example.com",
        jira_api_token=SecretStr("t"),
        jira_projects=["OPSDEMO"],
    )
    assert registry.missing_settings("jira", complete) == []
    assert isinstance(registry.get_adapter("jira", complete), FakeAdapter)


def test_integration_names_are_reserved_for_mcp_servers():
    with pytest.raises(ValidationError, match="built-in"):
        Settings(_env_file=None, mcp_servers=[McpServerSetting(name="jira", url="http://x/mcp")])


def test_the_defect_project_must_be_a_searched_project():
    with pytest.raises(ValidationError, match="JIRA_PROJECTS"):
        Settings(_env_file=None, jira_projects=["OPSDEMO"], jira_defect_project="PROD")
    ok = Settings(_env_file=None, jira_projects=["OPSDEMO"], jira_defect_project="OPSDEMO")
    assert ok.jira_defect_project == "OPSDEMO"


def test_credentials_are_secret():
    settings = Settings(_env_file=None, jira_api_token="tok-J1RA-zz", hubspot_token="tok-HUB-qq")
    assert "J1RA" not in repr(settings) and "HUB-qq" not in repr(settings)


# --- the HTTP helper ----------------------------------------------------------------


def test_request_json_sends_json_and_decodes_the_answer():
    sent: list[HttpRequest] = []

    def transport(request: HttpRequest) -> HttpResponse:
        sent.append(request)
        return HttpResponse(200, b'{"ok": true}')

    answer = request_json(
        transport,
        "POST",
        "https://x.example/api/search",
        headers={"Authorization": "Bearer t"},
        params={"q": "a b", "tag": ["x", "y"]},
        json_body={"n": 1},
        timeout=3,
    )
    assert answer == {"ok": True}
    request = sent[0]
    assert request.url == "https://x.example/api/search?q=a+b&tag=x&tag=y"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["Authorization"] == "Bearer t"
    assert json.loads(request.body or b"") == {"n": 1}
    assert request.timeout == 3


def test_request_json_errors_name_the_status_but_not_the_query():
    def transport(request: HttpRequest) -> HttpResponse:
        return HttpResponse(401, b"Unauthorized    please sign in")

    with pytest.raises(IntegrationError) as error:
        request_json(transport, "GET", "https://x.example/api/x", params={"secret": "s3"})
    assert error.value.status == 401
    assert "HTTP 401" in str(error.value) and "/api/x" in str(error.value)
    assert "s3" not in str(error.value)


def test_request_json_empty_and_non_json_answers():
    assert request_json(lambda r: HttpResponse(204, b""), "GET", "https://x.example") is None
    with pytest.raises(IntegrationError, match="isn't JSON"):
        request_json(lambda r: HttpResponse(200, b"<html>"), "GET", "https://x.example")


# --- the service and the API (database) ---------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_a_read_is_recorded_redacted_audited_and_citable(db_session, fake_grafana):
    call = IntegrationService(db_session, actor="engineer").call(
        "grafana", "query_metrics", {"service": "pos-api", "who": "ops@example.com"}
    )
    assert call.status == McpCallStatus.SUCCEEDED
    assert call.transport == "rest" and call.server == "grafana" and call.access == "read"
    assert call.evidence_id == f"EV-TOOL-{call.id}"
    assert "example.com" not in json.dumps(call.arguments)
    assert "jane.doe" not in (call.result or "") and "pos-api" in (call.result or "")
    event = db_session.scalars(
        select(AuditEvent).where(
            AuditEvent.action == "integration.called", AuditEvent.entity_id == str(call.id)
        )
    ).one()
    assert event.actor == "engineer"
    assert event.after["integration"] == "grafana"


@pytest.mark.usefixtures("require_database")
def test_failures_and_unknown_operations_are_recorded(db_session, fake_grafana):
    service = IntegrationService(db_session)
    broken = service.call("grafana", "broken")
    assert broken.status == McpCallStatus.FAILED
    assert "HTTP 500" in (broken.error or "") and "ops@example.com" not in (broken.error or "")
    down = service.call("grafana", "down")
    assert down.status == McpCallStatus.FAILED and down.error.startswith("Unreachable: ")
    refused = service.call("grafana", "delete_dashboard")
    assert refused.status == McpCallStatus.REFUSED
    ids = [broken.id, down.id, refused.id]
    stored = db_session.scalars(select(McpToolCall).where(McpToolCall.id.in_(ids))).all()
    assert len(stored) == 3


@pytest.mark.usefixtures("require_database")
def test_long_answers_are_shortened(db_session, fake_grafana, monkeypatch):
    monkeypatch.setattr(fake_grafana, "mcp_result_max_chars", 20)
    call = IntegrationService(db_session).call("grafana", "query_metrics", {"service": "x" * 99})
    assert call.truncated is True


@pytest.mark.usefixtures("require_database")
def test_statuses(db_session, fake_grafana, monkeypatch):
    monkeypatch.setattr(fake_grafana, "jira_adapter", "real")
    monkeypatch.setattr(fake_grafana, "jira_url", None)
    monkeypatch.setattr(fake_grafana, "crm_adapter", "mock")
    states = {s["name"]: s for s in IntegrationService(db_session).statuses()}
    assert states["grafana"]["state"] == "ok"
    assert states["grafana"]["detail"] == "Fake Grafana, all good"
    assert [op["name"] for op in states["grafana"]["operations"]][0] == "query_metrics"
    assert states["jira"]["state"] == "not_configured"
    assert "JIRA_URL" in states["jira"]["missing"]
    assert states["crm"]["state"] in ("not_available", "ok")  # ok once OPS-81 adds the mock

    monkeypatch.setitem(registry.FACTORIES, "grafana", {"mock": UnreachableAdapter})
    states = {s["name"]: s for s in IntegrationService(db_session).statuses()}
    assert states["grafana"]["state"] == "unreachable"
    assert "refused" in states["grafana"]["detail"]


@pytest.mark.usefixtures("require_database")
def test_api(api, fake_grafana, monkeypatch):  # noqa: F811
    listed = api.get("/api/integrations")
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json()] == ["jira", "grafana", "crm"]

    called = api.post(
        "/api/integrations/grafana/calls",
        json={"operation": "query_metrics", "arguments": {"service": "pos-api"}},
    )
    assert called.status_code == 200
    assert called.json()["transport"] == "rest"
    # It is in the shared external call log, with its evidence ID.
    again = api.get(f"/api/mcp/calls/{called.json()['id']}")
    assert again.json()["evidence_id"] == called.json()["evidence_id"]

    assert (
        api.post("/api/integrations/grafana/calls", json={"operation": "nope"}).status_code == 403
    )
    assert api.post("/api/integrations/nope/calls", json={"operation": "x"}).status_code == 404
    monkeypatch.setattr(fake_grafana, "jira_adapter", "off")
    off = api.post("/api/integrations/jira/calls", json={"operation": "search_issues"})
    assert off.status_code == 409 and "JIRA_ADAPTER" in off.json()["detail"]
