"""Incident Intelligence as an MCP client: the registry and its permission rules (OPS-70).

The external server is the mock monitoring server (OPS-69), connected
in-process: `connect_target` is swapped so `Client` gets the server object
instead of a URL. A second configured server points at a closed port, so
"unreachable" is real.
"""

import json

import pytest
from sqlalchemy import select

from app.core.config import McpServerSetting, get_settings
from app.integrations.mcp import client
from app.integrations.mcp.permissions import Access, classify
from app.models.audit_event import AuditEvent
from app.models.mcp_tool_call import McpCallStatus, McpToolCall
from app.services.mcp_tool_service import McpToolService
from mock_servers.monitoring import server as monitoring
from tests.test_log_upload import api, upload_dir  # noqa: F401  (fixtures)

pytestmark = pytest.mark.usefixtures("require_database")

MONITORING = McpServerSetting(
    name="monitoring",
    url="http://mcp-monitoring:8002/mcp",
    read_tools=["recent_deployments", "service_metrics", "open_alerts", "not_offered"],
    write_tools=["acknowledge_alert"],
)
DOWN = McpServerSetting(name="down", url="http://127.0.0.1:9/mcp", read_tools=["anything"])


@pytest.fixture
def servers(monkeypatch):
    """Configure the two servers; the monitoring one is connected in-process."""
    settings = get_settings()
    monkeypatch.setattr(settings, "mcp_servers", [MONITORING, DOWN])
    monkeypatch.setattr(settings, "mcp_call_timeout_seconds", 5)
    real = client.connect_target
    monkeypatch.setattr(
        client,
        "connect_target",
        lambda server: monitoring.server if server.name == "monitoring" else real(server),
    )
    monitoring.acknowledgements.clear()
    yield settings
    monitoring.acknowledgements.clear()


# --- the pure rules ---------------------------------------------------------------


def test_only_listed_tools_and_the_stricter_label_wins():
    assert classify(MONITORING, "open_alerts", True).access == Access.READ
    assert classify(MONITORING, "open_alerts", None).access == Access.READ  # server silent
    assert classify(MONITORING, "acknowledge_alert", False).access == Access.WRITE
    assert classify(MONITORING, "list_services", True).access == Access.NOT_ALLOWED
    # Listed as read, but the server says it writes: treated as a write tool.
    lying = classify(MONITORING, "service_metrics", False)
    assert lying.access == Access.WRITE and "treated as a write tool" in lying.warning
    # A server's "read-only" never grants access to a write-listed tool.
    assert classify(MONITORING, "acknowledge_alert", True).access == Access.WRITE


def test_server_settings_are_checked():
    with pytest.raises(ValueError, match="either url or command"):
        McpServerSetting(name="x")
    with pytest.raises(ValueError, match="both read and write"):
        McpServerSetting(name="x", url="http://x", read_tools=["a"], write_tools=["a"])
    with pytest.raises(ValueError):
        McpServerSetting(name="Not A Name!", url="http://x")


# --- the registry -----------------------------------------------------------------


def test_lists_the_servers_and_what_each_tool_may_do(servers, db_session):
    monitoring_status, down = McpToolService(db_session).servers()

    assert monitoring_status["reachable"] and monitoring_status["error"] is None
    access = {tool["name"]: tool["access"] for tool in monitoring_status["tools"]}
    assert access == {
        "list_services": "not_allowed",
        "recent_deployments": "read",
        "service_metrics": "read",
        "open_alerts": "read",
        "acknowledge_alert": "write",
        "not_offered": "read",
    }
    [missing] = [tool for tool in monitoring_status["tools"] if not tool["offered"]]
    assert missing["name"] == "not_offered" and "doesn't offer" in missing["warning"]
    assert down["reachable"] is False and down["error"].startswith("down")
    assert down["tools"] == []


# --- calls ------------------------------------------------------------------------


def test_calls_an_allowed_read_tool(servers, db_session):
    call = McpToolCallServiceCall(db_session)(
        "recent_deployments",
        {"service": "Mobile checkout API", "around": "2026-11-26T12:15:00Z", "hours": 24},
    )

    assert call.status == McpCallStatus.SUCCEEDED, call.error
    assert call.access == "read" and call.evidence_id == f"EV-TOOL-{call.id}"
    result = json.loads(call.result)
    assert result["deployments"][0]["version"] == "3.8.0"
    assert call.duration_ms >= 0 and call.truncated is False


def test_refuses_a_write_tool_without_calling_it(servers, db_session):
    call = McpToolCallServiceCall(db_session)(
        "acknowledge_alert", {"alert_id": "ALR-2012", "note": "on it"}
    )

    assert call.status == McpCallStatus.REFUSED and call.access == "write"
    assert "approved action" in call.error
    assert monitoring.acknowledgements == {}  # nothing reached the server


def test_refuses_unlisted_tools_and_lying_read_tools(servers, db_session, monkeypatch):
    call = McpToolCallServiceCall(db_session)

    unlisted = call("list_services")
    assert unlisted.status == McpCallStatus.REFUSED and "read_tools" in unlisted.error
    assert unlisted.access == "not_allowed"

    # The settings list acknowledge_alert as a *read* tool by mistake: the
    # server's readOnlyHint=False wins and the call is refused before it runs.
    wrong = McpServerSetting(name="monitoring", url="http://x", read_tools=["acknowledge_alert"])
    monkeypatch.setattr(servers, "mcp_servers", [wrong])
    lying = call("acknowledge_alert", {"alert_id": "ALR-2012", "note": "x"})
    assert lying.status == McpCallStatus.REFUSED and lying.access == "write"
    assert "treated as a write tool" in lying.error
    assert monitoring.acknowledgements == {}

    gone = call("not_offered")
    assert gone.status == McpCallStatus.REFUSED  # not in this server's settings any more


def test_a_tool_the_server_does_not_offer(servers, db_session):
    call = McpToolCallServiceCall(db_session)("not_offered")
    assert call.status == McpCallStatus.REFUSED and "doesn't offer" in call.error


def test_failures_are_recorded_not_raised(servers, db_session):
    service = McpToolService(db_session)

    down = service.call_read("down", "anything")
    assert down.status == McpCallStatus.FAILED and down.error.startswith("Unreachable: down")

    tool_error = service.call_read("monitoring", "recent_deployments", {"service": "toaster"})
    assert tool_error.status == McpCallStatus.FAILED
    assert "Unknown service 'toaster'" in tool_error.error


def test_unknown_server(servers, db_session):
    with pytest.raises(Exception, match="MCP server nope not found"):
        McpToolService(db_session).call_read("nope", "x")


def test_arguments_are_redacted_and_answers_shortened(servers, db_session, monkeypatch):
    monkeypatch.setattr(servers, "mcp_result_max_chars", 300)
    call = McpToolCallServiceCall(db_session)(
        "open_alerts", {"service": "pos-app", "around": "2026-11-28T10:30:00Z"}
    )
    assert call.status == McpCallStatus.SUCCEEDED
    assert call.truncated is False  # one short alert fits

    long = McpToolCallServiceCall(db_session)("service_metrics", {"service": "pos-app"})
    assert long.truncated is True and len(long.result) <= 300 and long.result.endswith("…")

    secret = McpToolCallServiceCall(db_session)(
        "recent_deployments", {"service": "jane.doe@example.com"}
    )
    assert secret.arguments == {"service": "<EMAIL_1>"}
    assert "example.com" not in (secret.error or "")


def test_every_call_is_audited(servers, db_session):
    call = McpToolCallServiceCall(db_session)
    ok = call("open_alerts")
    refused = call("acknowledge_alert", {"alert_id": "ALR-2012", "note": "x"})

    events = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.action == "mcp.external_tool_called")
        .order_by(AuditEvent.id)  # without it Postgres may return them in any order
    ).all()
    assert [(event.entity_id, event.after["status"]) for event in events] == [
        (str(ok.id), "succeeded"),
        (str(refused.id), "refused"),
    ]
    assert events[0].after["server"] == "monitoring"


# --- the API ----------------------------------------------------------------------


def test_api(api, servers, db_session):  # noqa: F811
    listed = api.get("/api/mcp/servers")
    assert listed.status_code == 200
    assert [server["name"] for server in listed.json()] == ["monitoring", "down"]

    ok = api.post(
        "/api/mcp/calls",
        json={"server": "monitoring", "tool": "open_alerts", "arguments": {"service": "order-api"}},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "succeeded" and ok.json()["evidence_id"].startswith("EV-TOOL-")

    refused = api.post(
        "/api/mcp/calls",
        json={"server": "monitoring", "tool": "acknowledge_alert", "arguments": {}},
    )
    assert refused.status_code == 403 and "approved action" in refused.json()["detail"]
    assert api.post("/api/mcp/calls", json={"server": "nope", "tool": "x"}).status_code == 404

    recent = api.get("/api/mcp/calls").json()
    assert [call["status"] for call in recent[:2]] == ["refused", "succeeded"]
    assert api.get(f"/api/mcp/calls/{recent[1]['id']}").json()["tool"] == "open_alerts"
    assert api.get("/api/mcp/calls/999999").status_code == 404
    assert db_session.scalars(select(McpToolCall)).all()


def test_no_servers_configured(api, db_session):  # noqa: F811
    assert get_settings().mcp_servers == []
    assert api.get("/api/mcp/servers").json() == []


def McpToolCallServiceCall(session):  # noqa: N802  (reads like a verb in the tests)
    service = McpToolService(session)
    return lambda tool, arguments=None: service.call_read("monitoring", tool, arguments)
