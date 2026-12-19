"""The multi-agent investigation (IIAPP-7, ADR 0027): the supervisor's routing,
the critic sending a report back once, the question to the engineer, and the
agents' tool allow-lists checked together with the user's permissions.

The behaviour both modes share is tested in both modes in
tests/test_investigations.py.
"""

import pytest
from sqlalchemy import select

from app.agents import supervisor, toolbox
from app.agents.toolbox import Tool
from app.core.config import get_settings
from app.core.permissions import Permission, Principal, acting_principal, permissions_for
from app.models.audit_event import AuditEvent
from app.models.llm_call import LlmCall
from app.models.mcp_tool_call import McpToolCall
from app.models.user import Role
from app.preprocessing.evidence_check import EvidenceCheck, Gap
from app.services.auth_service import AuthService
from tests.test_auth import PASSWORD, WRITE, auth_on, sign_in  # noqa: F401  (fixture)
from tests.test_investigation_tools import MONITORING, incident, servers  # noqa: F401
from tests.test_investigations import scripted, start  # noqa: F401  (fixture)
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)
from tests.test_second_pass_investigation import (
    incident_with_pool_log,
    message,
    statuses,
    weak_answer,
)

pytestmark = pytest.mark.usefixtures("require_database")

# An edge proxy blaming order-api, whose logs aren't uploaded: a gap.
PROXY_LOG = b"".join(
    b"2026-12-03 08:1%d:16,031 ERROR [exec-5] c.a.edge.UpstreamProxy - upstream order-api "
    b"prematurely closed connection while reading response header, returned 502\n" % n
    for n in range(6)
)


@pytest.fixture
def multi(monkeypatch):
    monkeypatch.setattr(get_settings(), "agent_mode", "multi")


def evidence(level: str, gaps: int = 0) -> dict:
    gap = Gap("missing_logs", "No logs from order-api.")
    return EvidenceCheck(level=level, gaps=[gap] * gaps).to_json()


# --- the supervisor (no database) --------------------------------------------------------


def test_the_supervisor_routes_from_the_state_alone():
    route = supervisor.next_agent
    assert route({}, ask_engineer=True) == "log_analyst"
    assert route({"evidence_check": evidence("none")}, ask_engineer=True) == "report"
    thin = {"evidence_check": evidence("thin", gaps=1)}
    assert route(thin, ask_engineer=True) == "engineer_question"
    assert route(thin, ask_engineer=False) == "knowledge_agent"
    data = {"evidence_check": evidence("enough"), "knowledge_done": True}
    assert route(data, ask_engineer=True) == "tools_agent"
    data |= {"tools_done": True}
    assert route(data, ask_engineer=True) == "rca_writer"
    data |= {"report": {}}
    assert route(data, ask_engineer=True) == "critic"
    assert route(data | {"reviewed": True}, ask_engineer=True) == "report"
    sent_back = data | {"reviewed": True, "sent_back": True}
    assert route(sent_back, ask_engineer=True) == "rca_revision"
    # Once revised, never again: the critic sends a report back once.
    assert route(sent_back | {"revised": True}, ask_engineer=True) == "report"


def test_each_agent_has_only_its_own_tools(db_session):
    allowed = toolbox.AGENT_TOOLS
    assert allowed["critic"] == frozenset()
    assert Tool.MCP_READ not in allowed["knowledge_agent"]
    assert Tool.MODEL_CALL not in allowed["tools_agent"]
    assert allowed["investigator"] == frozenset(Tool)  # single mode: one agent, every tool

    reason = toolbox.refusal(db_session, "knowledge_agent", Tool.MCP_READ, 7)
    assert reason == "The knowledge_agent may not use mcp.read (not on its allow-list)."
    assert toolbox.refusal(db_session, "knowledge_agent", Tool.KNOWLEDGE_SEARCH, 7) is None
    with pytest.raises(toolbox.ToolNotAllowed):
        toolbox.require(db_session, "critic", Tool.MODEL_CALL, 7)
    events = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "agent.tool_denied")
    ).all()
    assert [(e.entity_id, e.after["agent"], e.after["tool"]) for e in events] == [
        ("7", "knowledge_agent", "mcp.read"),
        ("7", "critic", "model.call"),
    ]


def test_an_agent_never_has_more_than_its_user(db_session):
    # A tools agent may read MCP servers, but not for a user without tool:call.
    reader = Principal("vic@example.com", Role.VIEWER, permissions_for(Role.VIEWER))
    with acting_principal(reader):
        reason = toolbox.refusal(db_session, "tools_agent", Tool.MCP_READ, 3)
    assert reason is not None and "tool:call" in reason and "vic@example.com" in reason


# --- the whole investigation ----------------------------------------------------------------


@pytest.mark.usefixtures("multi")
def test_the_critic_sends_a_weak_report_back_once(api, db_session, scripted):  # noqa: F811
    incident_id, file_id = incident_with_pool_log(api)
    # The revision is weak too: there is still no third attempt.
    provider = scripted(weak_answer(file_id), weak_answer(file_id))

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    steps = statuses(body)
    assert steps["critic"] == steps["rca_revision"] == "succeeded"
    assert message(body, "critic").startswith("Sent the report back to the RCA writer:")
    assert message(body, "supervisor").endswith("rca_writer → critic → rca_revision → report.")
    assert len(provider.requests) == 2  # the first draft and one revision, no more
    purposes = [c.purpose for c in db_session.scalars(select(LlmCall).order_by(LlmCall.id))]
    assert purposes == ["rca", "rca_second_pass"]
    assert [attempt["number"] for attempt in body["attempts"]] == [1, 2]
    # A cited report, and the AI's causes are only ever suspected.
    report = body["report"]
    assert report["citation_check"] is not None and report["content"]["suspected_causes"]
    assert {cause["status"] for cause in body["root_causes"]} == {"suspected"}


@pytest.mark.usefixtures("multi")
def test_nothing_to_analyse_goes_straight_to_the_report(api, db_session):  # noqa: F811
    incident_id = create_incident(api, "Nothing uploaded yet")

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert message(body, "supervisor") == "Next: report. Route so far: log_analyst → report."
    skipped = [s for s in body["steps"] if s["status"] == "skipped"]
    assert {s["name"] for s in skipped} == {
        "engineer_question",
        "knowledge_agent",
        "tools_agent",
        "rca_writer",
        "critic",
        "rca_revision",
    }
    assert all("no parsed logs or timeline markers" in s["message"] for s in skipped)
    assert db_session.scalars(select(LlmCall)).all() == []


@pytest.mark.usefixtures("multi")
def test_the_log_analyst_asks_about_gaps_and_waits(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "investigation_ask_engineer", True)
    incident_id = create_incident(api, "Orders failing at the edge")
    assert upload(api, incident_id, "edge.log", PROXY_LOG).status_code == 201

    waiting = start(api, incident_id).json()

    assert waiting["status"] == "waiting", waiting["error"]
    assert waiting["question"]["step"] == "engineer_question"
    answered = api.post(
        f"/api/investigations/{waiting['id']}/answer", json={"option": "continue"}
    ).json()
    assert answered["status"] == "succeeded", answered["error"]
    assert "continue without it" in message(answered, "engineer_question")
    assert answered["report"] is not None


@pytest.mark.usefixtures("auth_on")
@pytest.mark.parametrize("mode", ["single", "multi"])
def test_a_token_without_tool_call_cant_make_an_agent_call_tools(
    api,  # noqa: F811
    db_session,
    servers,  # noqa: F811
    monkeypatch,
    mode,
):
    """IIAPP-7 done-when: the agents can't call a tool their user couldn't."""
    monkeypatch.setattr(get_settings(), "agent_mode", mode)
    servers(MONITORING)
    ana = AuthService(db_session).create_user("ana@example.com", PASSWORD, Role.ENGINEER)
    _, secret = AuthService(db_session).create_api_token(
        ana, "no tools", 1, ["incident:read", "incident:write", "investigation:run"]
    )
    bearer = {"Authorization": f"Bearer {secret}"}
    api.headers.update(bearer)  # every call below is the token's
    incident_id = incident(api)

    body = api.post(f"/api/incidents/{incident_id}/investigations").json()

    assert body["status"] == "succeeded", body["error"]
    step = "external_tools" if mode == "single" else "tools_agent"
    step_message = message(body, step)
    assert "needs the permission tool:call" in step_message
    assert db_session.scalars(select(McpToolCall)).all() == []  # nothing was called
    denied = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "agent.tool_denied")
    ).all()
    assert [(e.actor, e.after["tool"]) for e in denied] == [("ana@example.com", "mcp.read")]
    assert body["report"] is not None  # written without the tools

    # The same engineer signed in with all their permissions: the agents use the tools.
    api.headers.pop("Authorization")
    assert sign_in(api, "ana@example.com").status_code == 200
    api.headers.update(WRITE)
    second = api.post(f"/api/incidents/{incident(api)}/investigations").json()
    assert second["status"] == "succeeded", second["error"]
    assert len(second["tool_calls"]) == 2
    assert all(call["status"] == "succeeded" for call in second["tool_calls"])
    assert Permission.TOOL_CALL in permissions_for(Role.ENGINEER)
