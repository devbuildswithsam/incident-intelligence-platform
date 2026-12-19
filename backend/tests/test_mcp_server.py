"""Incident Intelligence's own MCP server (OPS-68, ADR 0015): read-only, redacted, audited.

The tests talk to the server the way an AI client does, through the SDK's
`Client`, connected in-process (no port, no subprocess) and using the test's
rolled-back session. One test starts the real stdio entry point.
"""

import json
import sys
from contextlib import nullcontext
from datetime import UTC, datetime

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp import Client, StdioServerParameters
from sqlalchemy import select

from app.mcp import server as mcp_server
from app.models.audit_event import AuditEvent
from app.models.job import Job, JobStatus
from app.models.llm_call import LlmCall
from tests.test_investigations import LOG, start
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")

TOOLS = ["search_incidents", "get_incident", "search_knowledge", "evidence"]

# Only proxy logs that blame order-api: thin evidence, so the investigation
# stops and waits for an answer (OPS-64). Defined here, not imported: importing
# a test module twice registers its test job types twice.
PROXY_LOG = b"".join(
    b"2026-12-03 08:1%d:16,031 ERROR [exec-5] c.a.edge.UpstreamProxy - upstream order-api "
    b"prematurely closed connection while reading response header, returned 502\n" % n
    for n in range(6)
)


@pytest.fixture
def mcp(db_session, monkeypatch):
    """Call a tool like a client would. Returns (is_error, structured result or error text)."""
    monkeypatch.setattr(mcp_server, "open_session", lambda: nullcontext(db_session))

    def call(tool: str, arguments: dict | None = None):
        async def run():
            async with Client(mcp_server.server) as client:
                result = await client.call_tool(tool, arguments or {})
                if result.is_error:
                    return True, result.content[0].text
                return False, result.structured_content

        return anyio.run(run)

    return call


def list_tools():
    async def run():
        async with Client(mcp_server.server) as client:
            return (await client.list_tools()).tools

    return anyio.run(run)


def ref_of(api, incident_id: int) -> str:  # noqa: F811
    return api.get(f"/api/incidents/{incident_id}").json()["external_ref"]


def test_only_read_only_tools():
    tools = list_tools()

    assert [tool.name for tool in tools] == TOOLS
    for tool in tools:
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.annotations.destructive_hint is False, tool.name
        assert tool.description  # a model needs to know what each one is for


def test_search_incidents(api, mcp):  # noqa: F811
    create_incident(api, "Checkout payments timing out")
    create_incident(api, "Printer offline on floor 3")

    error, found = mcp("search_incidents", {"query": "checkout", "limit": 5})

    assert not error
    assert found["total"] == 1
    [incident] = found["incidents"]
    assert incident["title"] == "Checkout payments timing out"
    assert incident["ref"].startswith("INC-") and incident["status"] == "New"
    error, message = mcp("search_incidents", {"status": ["Bogus"]})
    assert error and "Input should be 'New'" in message


def test_get_incident_is_redacted(api, mcp):  # noqa: F811
    incident_id = create_incident(api, "Checkout payments timing out")
    assert upload(api, incident_id, "payments.log", LOG).status_code == 201
    ref = ref_of(api, incident_id)

    error, incident = mcp("get_incident", {"ref": ref})

    assert not error, incident
    assert incident["ref"] == ref and incident["latest_report"] is None
    [group, *_] = incident["error_groups"]
    assert group["evidence_id"].startswith("EV-GRP-") and group["count"] == 2
    assert group["samples"] and group["samples"][0].startswith("EV-LOG-")
    assert any(event["kind"] == "error_first_seen" for event in incident["timeline"])
    # The log's email addresses never leave Incident Intelligence.
    text = json.dumps(incident)
    assert "example.com" not in text

    error, line = mcp("evidence", {"evidence_id": group["samples"][0]})
    assert not error, line
    assert line["kind"] == "log_entry" and line["incident"] == ref
    assert "<EMAIL_1>" in line["message"] and "example.com" not in line["message"]


def test_get_incident_by_id_and_errors(api, mcp):  # noqa: F811
    incident_id = create_incident(api)
    assert mcp("get_incident", {"ref": str(incident_id)})[1]["ref"] == ref_of(api, incident_id)
    error, message = mcp("get_incident", {"ref": "INC-99999"})
    assert error and "Incident INC-99999 not found" in message
    error, message = mcp("evidence", {"evidence_id": "not-an-id"})
    assert error and "evidence ID" in message


def test_the_report_and_root_causes(api, mcp):  # noqa: F811
    incident_id = create_incident(api, "Checkout payments timing out")
    assert upload(api, incident_id, "payments.log", LOG).status_code == 201
    assert start(api, incident_id).json()["status"] == "succeeded"

    report = mcp("get_incident", {"ref": ref_of(api, incident_id)})[1]

    assert report["latest_report"]["summary"]
    assert report["latest_report"]["suspected_causes"]
    assert [cause["status"] for cause in report["root_causes"]] == ["suspected"]


def test_search_knowledge_with_an_empty_knowledge_base(mcp, db_session):
    error, result = mcp("search_knowledge", {"query": "database pool exhausted"})

    assert not error
    assert result["status"] == "insufficient_evidence" and result["passages"] == []
    assert db_session.scalars(select(LlmCall)).all() == []  # no model was asked


def test_every_call_is_audited(api, mcp, db_session):  # noqa: F811
    mcp("search_incidents", {"query": "anything"})
    mcp("get_incident", {"ref": "INC-99999"})  # failed calls aren't audited

    events = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "mcp.tool_called")
    ).all()
    [event] = events
    assert (event.actor, event.entity_type, event.entity_id) == (
        "mcp-client",
        "mcp_tool",
        "search_incidents",
    )
    assert event.after["arguments"]["query"] == "anything"


def test_reading_never_answers_a_waiting_question(api, mcp, db_session):  # noqa: F811
    """InvestigationService.get gives expired questions their default answer (a
    write). The MCP server must not do that, even for an overdue question."""
    incident_id = create_incident(api, "Order history returns 502")
    assert upload(api, incident_id, "edge-proxy.log", PROXY_LOG).status_code == 201
    body = start(api, incident_id).json()
    assert body["status"] == "waiting"
    job = db_session.get(Job, body["job_id"])
    job.question = {**job.question, "deadline": datetime(2020, 1, 1, tzinfo=UTC).isoformat()}
    db_session.commit()

    assert not mcp("get_incident", {"ref": ref_of(api, incident_id)})[0]

    db_session.refresh(job)
    assert job.status == JobStatus.WAITING


def test_http_rejects_other_hosts(monkeypatch):
    """DNS-rebinding protection: only localhost and the configured hosts."""
    monkeypatch.setattr(mcp_server.get_settings(), "mcp_server_allowed_hosts", "mcp:*, other:8001")
    assert mcp_server._extra_hosts(" mcp:*, other:8001 ,") == ["mcp:*", "other:8001"]
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    headers = {"accept": "application/json, text/event-stream"}
    with TestClient(mcp_server.http_app()) as http:
        bad = http.post("/mcp", json=ping, headers={**headers, "host": "evil.example"})
        good = http.post("/mcp", json=ping, headers={**headers, "host": "mcp:8001"})
    assert bad.status_code == 421
    assert good.status_code != 421


def test_the_stdio_entry_point_starts():
    """`python -m app.mcp.server` is what Claude Code / Desktop run."""
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp.server"])

    async def run():
        async with Client(params) as client:
            return [tool.name for tool in (await client.list_tools()).tools]

    assert anyio.run(run) == TOOLS
