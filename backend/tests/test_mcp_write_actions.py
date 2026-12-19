"""External MCP write tools run only through approved pending actions (OPS-72).

The external server is the mock monitoring server (OPS-69), connected
in-process. Its write tool, `acknowledge_alert`, keeps what it was asked in
memory (`monitoring.acknowledgements`), so "nothing reached the server" is
something a test can see.
"""

import ast
from pathlib import Path

import anyio
import pytest
from sqlalchemy import select

from app.core.config import McpServerSetting, get_settings
from app.integrations.actions import ApprovedAction, NotApproved
from app.integrations.mcp import client
from app.models.audit_event import AuditEvent
from app.models.mcp_tool_call import McpCallStatus, McpToolCall
from app.models.pending_action import ActionStatus, ActionType, PendingAction
from app.scripts import mcp_check
from app.services.mcp_tool_service import McpToolService
from mock_servers.monitoring import server as monitoring
from tests.test_log_upload import api, create_incident, upload_dir  # noqa: F401  (fixtures)

pytestmark = pytest.mark.usefixtures("require_database")

APP = Path(__file__).resolve().parents[1] / "app"
MONITORING = McpServerSetting(
    name="monitoring",
    url="http://mcp-monitoring:8002/mcp",
    read_tools=["open_alerts"],
    write_tools=["acknowledge_alert", "not_offered"],
)
ACK = {
    "server": "monitoring",
    "tool": "acknowledge_alert",
    "arguments": {
        "alert_id": "ALR-2012",
        "note": "Looking at the release, reach me at a@b.example",
    },
    "reason": "The rollback is under way.",
}


@pytest.fixture
def servers(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "mcp_servers", [MONITORING])
    monkeypatch.setattr(settings, "mcp_call_timeout_seconds", 5)
    monkeypatch.setattr(client, "connect_target", lambda server: monitoring.server)
    monitoring.acknowledgements.clear()
    yield settings
    monitoring.acknowledgements.clear()


def draft(api, payload=ACK):  # noqa: F811
    response = api.post(
        f"/api/incidents/{create_incident(api)}/actions",
        json={"type": "mcp_tool", "payload": payload},
    )
    return response


def act(api, action_id: int, verb: str):  # noqa: F811
    return api.post(f"/api/actions/{action_id}/{verb}")


# --- the happy path ----------------------------------------------------------------


def test_a_write_tool_runs_only_after_approval(api, servers, db_session):  # noqa: F811
    response = draft(api)
    assert response.status_code == 201, response.text
    action = response.json()
    assert action["type"] == "mcp_tool" and action["target_system"] == "mcp"
    assert action["status"] == "draft"

    # A draft can't run, and nothing reached the server.
    assert act(api, action["id"], "execute").status_code == 409
    assert monitoring.acknowledgements == {}
    assert db_session.scalars(select(McpToolCall)).all() == []

    edited = api.patch(
        f"/api/actions/{action['id']}",
        json={"payload": {**ACK, "arguments": {"alert_id": "ALR-2012", "note": "Rolling back."}}},
    )
    assert edited.status_code == 200, edited.text
    assert act(api, action["id"], "approve").json()["status"] == "approved"

    done = act(api, action["id"], "execute").json()

    assert done["status"] == "executed", done["error"]
    assert done["executor"] == "mcp"
    assert monitoring.acknowledgements["ALR-2012"]["note"] == "Rolling back."
    call = db_session.get(McpToolCall, int(done["result"]["external_ref"].removeprefix("EV-TOOL-")))
    assert call.access == "write" and call.status == McpCallStatus.SUCCEEDED
    assert call.action_id == action["id"] and call.investigation_id is None
    assert done["result"]["target_system"] == "mcp:monitoring"
    assert "ALR-2012" in done["result"]["result"]
    # Audited twice: the call, and the action's steps.
    events = db_session.scalars(select(AuditEvent.action).order_by(AuditEvent.id)).all()
    assert events[-2:] == ["mcp.external_tool_called", "pending_action.executed"]
    # Runs once.
    assert act(api, action["id"], "execute").status_code == 409


def test_arguments_are_redacted_when_recorded(api, servers, db_session):  # noqa: F811
    action = draft(api).json()
    act(api, action["id"], "approve")
    act(api, action["id"], "execute")

    [call] = db_session.scalars(select(McpToolCall)).all()
    assert "b.example" not in str(call.arguments) and "<EMAIL_1>" in call.arguments["note"]


# --- what can't be drafted ----------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "field", "message"),
    [
        ({**ACK, "server": "nope"}, "payload.server", "Not a server in MCP_SERVERS"),
        ({**ACK, "tool": "open_alerts"}, "payload.tool", "A read tool"),
        ({**ACK, "tool": "list_services"}, "payload.tool", "write_tools"),
        ({"server": "monitoring"}, "payload.tool", "Field required"),
    ],
)
def test_only_configured_write_tools_can_be_drafted(api, servers, payload, field, message):  # noqa: F811
    response = draft(api, payload)
    assert response.status_code == 422
    detail = response.json()["detail"][0]
    assert detail["loc"][-1] == field and message in detail["msg"]


# --- failures are recorded ---------------------------------------------------------


def test_a_tool_error_fails_the_action(api, servers, db_session):  # noqa: F811
    action = draft(api, {**ACK, "arguments": {"alert_id": "ALR-0000", "note": "x"}}).json()
    act(api, action["id"], "approve")

    failed = act(api, action["id"], "execute").json()

    assert failed["status"] == "failed" and "McpWriteFailed" in failed["error"]
    [call] = db_session.scalars(select(McpToolCall)).all()
    assert call.status == McpCallStatus.FAILED and call.action_id == action["id"]


def test_settings_are_checked_again_when_it_runs(api, servers, db_session, monkeypatch):  # noqa: F811
    action = draft(api).json()
    act(api, action["id"], "approve")
    # Between approval and execution, the tool was taken out of write_tools.
    narrower = McpServerSetting(name="monitoring", url="http://x", read_tools=["open_alerts"])
    monkeypatch.setattr(servers, "mcp_servers", [narrower])

    failed = act(api, action["id"], "execute").json()

    assert failed["status"] == "failed"
    [call] = db_session.scalars(select(McpToolCall)).all()
    assert call.status == McpCallStatus.REFUSED and "any more" in call.error
    assert monitoring.acknowledgements == {}


def test_a_tool_the_server_does_not_offer(api, servers, db_session):  # noqa: F811
    action = draft(api, {**ACK, "tool": "not_offered"}).json()
    act(api, action["id"], "approve")
    assert act(api, action["id"], "execute").json()["status"] == "failed"
    [call] = db_session.scalars(select(McpToolCall)).all()
    assert call.status == McpCallStatus.REFUSED and "doesn't offer" in call.error


# --- there is no other path ---------------------------------------------------------


def test_call_write_needs_an_approved_action(servers, db_session):
    service = McpToolService(db_session)
    action = PendingAction(
        id=1,
        incident_id=1,
        type=ActionType.MCP_TOOL,
        target_system="mcp",
        payload=ACK,
        status=ActionStatus.DRAFT,
    )
    for not_approved in (action, ACK, None):
        with pytest.raises(NotApproved):
            service.call_write(not_approved)  # type: ignore[arg-type]
    with pytest.raises(NotApproved):  # and one can't be made without the check
        ApprovedAction(1, 1, ActionType.MCP_TOOL, "mcp", ACK, "someone")
    with pytest.raises(NotApproved):
        ApprovedAction.from_action(action)
    assert monitoring.acknowledgements == {}


def test_call_write_refuses_other_action_types(servers, db_session):
    work_note = PendingAction(
        id=1,
        incident_id=1,
        type=ActionType.WORK_NOTE,
        target_system="itsm",
        payload=ACK,
        status=ActionStatus.APPROVED,
        approved_by="someone",
    )
    with pytest.raises(NotApproved):
        McpToolService(db_session).call_write(ApprovedAction.from_action(work_note))


def test_the_read_path_still_refuses_write_tools(api, servers):  # noqa: F811
    refused = api.post(
        "/api/mcp/calls",
        json={"server": "monitoring", "tool": "acknowledge_alert", "arguments": ACK["arguments"]},
    )
    assert refused.status_code == 403
    assert monitoring.acknowledgements == {}


def _calls(attribute: str) -> list[str]:
    """Files under app/ that call `<something>.<attribute>(...)`."""
    found = []
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == attribute
            ):
                found.append(path.relative_to(APP).as_posix())
    return sorted(found)


def test_no_other_code_path_reaches_a_write_tool():
    """Statically, under app/:

    - Incident Intelligence's MCP client (`client.call_tool`) runs in one place;
    - `call_write` has one caller, `McpWriteExecutor`, which only
      `ActionService.execute` builds, after `ApprovedAction.from_action`;
    - the SDK's `Client` is opened only by our client module and the
      developer check script, which calls read-only tools only (next test).
    """
    assert _calls("call_tool") == [
        "integrations/mcp/client.py",  # the SDK call inside our client
        "scripts/mcp_check.py",  # the developer check, read-only tools only
        "services/mcp_tool_service.py",  # McpToolService._invoke
    ]
    assert _calls("call_write") == ["services/mcp_tool_service.py"]
    assert _built("McpWriteExecutor") == ["services/action_service.py"]
    assert _built("Client") == ["integrations/mcp/client.py", "scripts/mcp_check.py"]
    service = (APP / "services" / "mcp_tool_service.py").read_text(encoding="utf-8")
    assert service.count("client.call_tool(") == 1


def _built(name: str) -> list[str]:
    """Files under app/ that call `<name>(...)` directly."""
    found = []
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == name
            ):
                found.append(path.relative_to(APP).as_posix())
    return sorted(found)


def test_the_check_script_never_calls_a_write_tool(capsys):
    monitoring.acknowledgements.clear()
    code = anyio.run(
        mcp_check.check, monitoring.server, "acknowledge_alert", {"alert_id": "ALR-2012"}
    )
    assert code == 1 and "only read-only tools" in capsys.readouterr().err
    assert monitoring.acknowledgements == {}
    assert anyio.run(mcp_check.check, monitoring.server, "list_services", {}) == 0
