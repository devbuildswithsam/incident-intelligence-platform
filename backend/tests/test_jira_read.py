"""Jira read (OPS-76): related past issues as cited evidence.

The mock adapter uses fictional issues. The real Jira Cloud adapter gets a
fake transport: the tests check the requests it would send (JQL limited to
JIRA_PROJECTS, credentials only in a header) and how it reads the answers.
No test talks to a real Jira.
"""

import base64
import json
from datetime import UTC, datetime

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.integrations.adapters import registry
from app.integrations.adapters.base import IncidentFacts
from app.integrations.adapters.jira import common
from app.integrations.adapters.jira.mock import MockJiraAdapter
from app.integrations.adapters.jira.real import JiraCloudAdapter
from app.integrations.http import (
    HttpRequest,
    HttpResponse,
    IntegrationError,
    IntegrationUnavailable,
)
from app.models.mcp_tool_call import McpCallStatus, McpToolCall
from app.services.integration_service import IntegrationService
from tests.test_investigations import LOG, start
from tests.test_log_upload import api, upload, upload_dir  # noqa: F401  (fixtures)

TOKEN = "jira-test-token-Zq81"


def real_settings(**extra) -> Settings:
    values = {
        "jira_adapter": "real",
        "jira_url": "https://fictional-site.atlassian.net/",
        "jira_email": "incident-intelligence-bot@example.com",
        "jira_api_token": SecretStr(TOKEN),
        "jira_projects": ["OPSDEMO"],
    }
    return Settings(_env_file=None, **{**values, **extra})


class FakeJira:
    """Records requests; answers from a dict of (method, path) -> (status, body)."""

    def __init__(self, answers: dict[tuple[str, str], tuple[int, object]] | None = None) -> None:
        self.sent: list[HttpRequest] = []
        self.answers = answers or {}

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.sent.append(request)
        path = request.url.split("/rest/api/3", 1)[1].split("?", 1)[0]
        status, body = self.answers.get((request.method, path), (404, {"errorMessages": ["nope"]}))
        return HttpResponse(status, json.dumps(body).encode())


def adf(text: str) -> dict:
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


ISSUE = {
    "key": "OPSDEMO-7",
    "fields": {
        "summary": "Payment gateway timeouts after upgrade",
        "issuetype": {"name": "Bug"},
        "status": {"name": "Done"},
        "resolution": {"name": "Fixed"},
        "created": "2026-08-14T09:20:00.000+0000",
        "resolutiondate": "2026-08-15T11:00:00.000+0000",
        "labels": ["payments"],
        "components": [{"name": "Payment gateway"}],
        "description": adf("Pool size reset to default. Reported by jane.doe@example.com"),
        "comment": {"comments": [{"body": adf("Fixed by restoring the pool size.")}]},
    },
}


# --- shared rules -------------------------------------------------------------------


def test_keywords_are_safe_and_skip_noise():
    words = common.keywords('Retail POS application"; DROP', "Card payments failing at the tills")
    assert words == ["retail", "pos", "drop", "card", "payments", "tills"]
    assert all(common.WORD.fullmatch(word) for word in words)


def test_investigation_reads_come_from_the_incident():
    facts = IncidentFacts(
        1, "Card payments timing out", "Payment gateway", datetime(2026, 11, 28, tzinfo=UTC)
    )
    [(operation, arguments)] = common.plan_investigation_reads(facts)
    assert operation == "search_issues"
    assert arguments == {
        "system": "Payment gateway",
        "text": "Card payments timing out",
        "until": "2026-11-29T00:00:00+00:00",
    }
    assert common.plan_investigation_reads(IncidentFacts(1, "the", "", None)) == []


# --- the mock -------------------------------------------------------------------------


def test_mock_search_finds_related_issues_in_the_window():
    jira = MockJiraAdapter(Settings(_env_file=None))
    answer = jira.read(
        "search_issues", {"system": "Payment gateway", "text": "timeouts", "until": "2026-11-29"}
    )
    keys = [issue["key"] for issue in answer["issues"]]
    assert keys[0] == "OPSDEMO-101"  # the most matching words
    assert "OPSDEMO-118" in keys
    assert answer["search"]["projects"] == ["OPSDEMO"]
    assert answer["search"]["since"] == "2025-11-29"

    before = jira.read("search_issues", {"system": "Payment gateway", "until": "2026-08-01"})
    assert before["issues"] == []  # every payment issue is newer than that


def test_mock_respects_projects_limits_and_keys():
    elsewhere = MockJiraAdapter(Settings(_env_file=None, jira_projects=["OTHER"]))
    assert elsewhere.read("search_issues", {"system": "Payment gateway"})["issues"] == []
    jira = MockJiraAdapter(Settings(_env_file=None, jira_max_results=2))
    assert len(jira.read("search_issues", {"text": "service gateway api database"})["issues"]) <= 2

    issue = jira.read("get_issue", {"key": "opsdemo-101"})
    assert issue["key"] == "OPSDEMO-101" and issue["comments"]
    with pytest.raises(IntegrationError, match="configured projects"):
        jira.read("get_issue", {"key": "OPS-1"})
    with pytest.raises(IntegrationError, match="issue key"):
        jira.read("get_issue", {"key": "OPSDEMO-1 OR project = OPS"})
    with pytest.raises(IntegrationError, match="searchable words"):
        jira.read("search_issues", {"text": "the and"})


# --- the real adapter, with a fake transport ------------------------------------------


def test_real_search_builds_its_own_jql_and_sends_credentials_in_a_header():
    fake = FakeJira({("POST", "/search/jql"): (200, {"issues": [ISSUE]})})
    jira = JiraCloudAdapter(real_settings(), fake)

    answer = jira.read(
        "search_issues",
        {
            "system": "Payment gateway",
            "text": "timeouts",
            "until": "2026-11-29T10:30:00+00:00",
            "jql": "project = OPS",  # not an argument: ignored
            "max_results": 99,
        },
    )

    [request] = fake.sent
    assert request.url == "https://fictional-site.atlassian.net/rest/api/3/search/jql"
    expected = base64.b64encode(f"incident-intelligence-bot@example.com:{TOKEN}".encode()).decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    assert TOKEN not in request.url
    body = json.loads(request.body or b"")
    assert body["jql"] == (
        'project in ("OPSDEMO") AND created >= "2025-11-29" AND created <= "2026-11-29 10:30" '
        'AND (text ~ "payment" OR text ~ "gateway") ORDER BY created DESC'
    )
    assert "project = OPS" not in body["jql"]
    assert body["maxResults"] == 3  # capped by JIRA_MAX_RESULTS
    [issue] = answer["issues"]
    assert issue["key"] == "OPSDEMO-7" and issue["status"] == "Done"
    assert issue["description"].startswith("Pool size reset to default.")
    assert issue["url"] == "https://fictional-site.atlassian.net/browse/OPSDEMO-7"


def test_real_never_passes_on_issues_outside_the_projects():
    stray = {**ISSUE, "key": "OPS-12"}
    fake = FakeJira({("POST", "/search/jql"): (200, {"issues": [stray]})})
    with pytest.raises(IntegrationError, match="outside the"):
        JiraCloudAdapter(real_settings(), fake).read("search_issues", {"system": "payments"})


def test_real_get_issue_and_errors():
    fake = FakeJira({("GET", "/issue/OPSDEMO-7"): (200, ISSUE)})
    jira = JiraCloudAdapter(real_settings(), fake)
    issue = jira.read("get_issue", {"key": "OPSDEMO-7"})
    assert issue["comments"] == ["Fixed by restoring the pool size."]
    assert "comment" in fake.sent[0].url  # asks for the comments

    denied = FakeJira({("POST", "/search/jql"): (401, {"errorMessages": ["Unauthorized"]})})
    with pytest.raises(IntegrationError) as error:
        JiraCloudAdapter(real_settings(), denied).read("search_issues", {"system": "payments"})
    assert error.value.status == 401 and TOKEN not in str(error.value)


def test_real_check():
    ok = FakeJira(
        {
            ("GET", "/myself"): (200, {"displayName": "A Person"}),
            ("GET", "/project/OPSDEMO"): (200, {}),
        }
    )
    detail = JiraCloudAdapter(real_settings(), ok).check()
    assert detail == "Signed in to fictional-site.atlassian.net; projects OPSDEMO"
    assert "A Person" not in detail

    no_project = FakeJira({("GET", "/myself"): (200, {})})
    with pytest.raises(IntegrationError, match="can't see project"):
        JiraCloudAdapter(real_settings(), no_project).check()


def test_registry_picks_mock_or_real():
    assert isinstance(
        registry.get_adapter("jira", Settings(_env_file=None, jira_adapter="mock")), MockJiraAdapter
    )
    assert isinstance(registry.get_adapter("jira", real_settings(), FakeJira()), JiraCloudAdapter)
    assert registry.get_adapter("jira", real_settings(jira_projects=[])) is None  # not configured


def test_project_keys_are_validated():
    with pytest.raises(ValueError, match="project keys"):
        Settings(_env_file=None, jira_projects=['OPS") OR project in ("X'])


# --- recorded, cited, on the incident (database) --------------------------------------


@pytest.fixture
def mock_jira(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "jira_adapter", "mock")
    monkeypatch.setattr(settings, "jira_projects", [])
    return settings


def incident(api, system="Payment gateway") -> int:  # noqa: F811
    response = api.post(
        "/api/incidents",
        json={
            "title": "Card payments timing out at the tills",
            "priority": "P1",
            "affected_system": system,
            "started_at": "2026-11-28T10:30:00Z",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.usefixtures("require_database")
def test_related_issues_for_an_incident(api, mock_jira):  # noqa: F811
    incident_id = incident(api)
    response = api.post(f"/api/incidents/{incident_id}/integrations/jira")
    assert response.status_code == 200, response.text
    [call] = response.json()
    assert call["transport"] == "rest" and call["server"] == "jira"
    assert call["tool"] == "search_issues" and call["status"] == "succeeded"
    assert call["arguments"]["system"] == "Payment gateway"
    assert "OPSDEMO-101" in call["result"]

    assert api.post("/api/incidents/999999/integrations/jira").status_code == 404
    mock_jira.jira_adapter = "off"
    assert api.post(f"/api/incidents/{incident_id}/integrations/jira").status_code == 409


@pytest.mark.usefixtures("require_database")
def test_a_failing_real_jira_is_recorded_without_the_token(db_session, monkeypatch):
    settings = get_settings()
    for name, value in real_settings().model_dump().items():
        if name.startswith("jira_"):
            monkeypatch.setattr(settings, name, value)

    def down(request: HttpRequest) -> HttpResponse:
        raise IntegrationUnavailable("fictional-site.atlassian.net didn't answer: timed out")

    call = IntegrationService(db_session, transport=down).call(
        "jira", "search_issues", {"system": "pos"}
    )
    assert call.status == McpCallStatus.FAILED and call.error.startswith("Unreachable: ")
    stored = db_session.get(McpToolCall, call.id)
    assert TOKEN not in json.dumps([stored.arguments, stored.error, stored.result])


@pytest.mark.usefixtures("require_database")
def test_the_investigation_cites_related_jira_issues(api, mock_jira, db_session):  # noqa: F811
    monkeypatch_servers = get_settings().mcp_servers
    assert monkeypatch_servers == []  # only Jira here
    incident_id = incident(api)
    assert upload(api, incident_id, "payments.log", LOG).status_code == 201

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    steps = {step["name"]: step for step in body["steps"]}
    assert steps["external_tools"]["message"].startswith("1 of 1 external tool call(s) answered")
    [call] = body["tool_calls"]
    assert (call["server"], call["tool"], call["transport"]) == ("jira", "search_issues", "rest")
    report = body["report"]
    cited = {i for finding in report["content"]["findings"] for i in finding["evidence_ids"]}
    assert call["evidence_id"] in cited
    assert report["citation_check"]["score"] == 1.0
    actors = db_session.scalars(select(McpToolCall.actor).where(McpToolCall.id == call["id"])).all()
    assert actors == ["incident-intelligence-ai"]
