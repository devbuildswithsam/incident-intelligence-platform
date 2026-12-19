"""Jira write (OPS-77): an approved `jira_defect` creates an issue in the test
project, and nothing else can write to Jira.

Jira is a fake transport here: the tests check what would be sent. No test
talks to a real Jira.
"""

import ast
import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from app.core.config import get_settings
from app.integrations import actions as actions_module
from app.integrations import http
from app.integrations.actions import ApprovedAction, MockActionExecutor
from app.integrations.adapters.jira.write import JiraDefectExecutor, adf_document, labels
from app.models.pending_action import ActionStatus, ActionType, PendingAction
from tests.test_log_upload import api, create_incident, upload_dir  # noqa: F401  (fixtures)

APP = Path(__file__).resolve().parents[1] / "app"
TOKEN = "jira-write-token-Kp20"

DEFECT = {
    "summary": "Mobile checkout: NPE without a delivery slot",
    "description": "Checkout returns HTTP 500 when no delivery slot is chosen.\nSee EV-GRP-1.",
    "priority": "P2",
    "labels": ["mobile checkout", "INC-10022"],
}


class FakeJira:
    def __init__(self, status: int = 201, body: object = None) -> None:
        self.sent: list[http.HttpRequest] = []
        self.status = status
        self.body = body if body is not None else {"id": "10001", "key": "OPSDEMO-42"}

    def __call__(self, request: http.HttpRequest) -> http.HttpResponse:
        self.sent.append(request)
        return http.HttpResponse(self.status, json.dumps(self.body).encode())


@pytest.fixture
def jira(monkeypatch):
    """Jira in real mode, with a fake transport in place of the network."""
    settings = get_settings()
    for name, value in {
        "jira_adapter": "real",
        "jira_url": "https://fictional-site.atlassian.net",
        "jira_email": "incident-intelligence-bot@example.com",
        "jira_api_token": SecretStr(TOKEN),
        "jira_projects": ["OPSDEMO"],
        "jira_defect_project": "OPSDEMO",
    }.items():
        monkeypatch.setattr(settings, name, value)
    fake = FakeJira()
    monkeypatch.setattr(http, "urllib_transport", fake)
    mock = MockActionExecutor()
    monkeypatch.setattr(actions_module, "_mock", mock)
    fake.settings = settings
    fake.mock = mock
    return fake


def draft(api, payload=DEFECT) -> dict:  # noqa: F811
    incident_id = create_incident(api)
    response = api.post(
        f"/api/incidents/{incident_id}/actions", json={"type": "jira_defect", "payload": payload}
    )
    assert response.status_code == 201, response.text
    return response.json()


def act(api, action_id: int, verb: str):  # noqa: F811
    return api.post(f"/api/actions/{action_id}/{verb}")


# --- through the API (database) -------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_an_approved_defect_creates_the_issue(api, jira):  # noqa: F811
    action = draft(api)
    assert act(api, action["id"], "execute").status_code == 409  # not approved yet
    assert jira.sent == []

    assert act(api, action["id"], "approve").status_code == 200
    body = act(api, action["id"], "execute").json()

    assert body["status"] == "executed", body["error"]
    assert body["executor"] == "jira"
    assert body["result"]["external_ref"] == "OPSDEMO-42"
    assert body["result"]["url"] == "https://fictional-site.atlassian.net/browse/OPSDEMO-42"
    [request] = jira.sent
    assert request.method == "POST"
    assert request.url == "https://fictional-site.atlassian.net/rest/api/3/issue"
    assert request.headers["Authorization"].startswith("Basic ")
    assert TOKEN not in request.url
    fields = json.loads(request.body or b"")["fields"]
    assert fields["project"] == {"key": "OPSDEMO"}
    assert fields["issuetype"] == {"name": "Bug"}
    assert fields["summary"] == DEFECT["summary"]
    assert fields["labels"] == ["incident-intelligence", "mobile-checkout", "INC-10022"]
    text = json.dumps(fields["description"])
    assert "Priority (Incident Intelligence): P2" in text and "See EV-GRP-1." in text
    assert f"pending action #{action['id']}" in text
    assert jira.mock.executed == []  # the mock wasn't used

    # Executed once: a second "Send" is refused, nothing more is sent.
    assert act(api, action["id"], "execute").status_code == 409
    assert len(jira.sent) == 1


@pytest.mark.usefixtures("require_database")
def test_a_jira_error_fails_the_action_without_leaking_the_token(api, jira):  # noqa: F811
    jira.status, jira.body = 400, {"errors": {"issuetype": "Specify a valid issue type"}}
    action = draft(api)
    act(api, action["id"], "approve")

    body = act(api, action["id"], "execute").json()

    assert body["status"] == "failed"
    assert "HTTP 400" in body["error"] and "valid issue type" in body["error"]
    assert TOKEN not in json.dumps(body)


@pytest.mark.usefixtures("require_database")
def test_mock_off_or_not_configured_uses_the_mock(api, jira):  # noqa: F811
    for mode, url in (("mock", "https://x.example"), ("off", "https://x.example"), ("real", None)):
        jira.settings.jira_adapter = mode
        jira.settings.jira_url = url
        action = draft(api)
        act(api, action["id"], "approve")
        body = act(api, action["id"], "execute").json()
        assert body["executor"] == "mock" and body["result"]["external_ref"].startswith("MOCK-DEF-")
    assert jira.sent == []


@pytest.mark.usefixtures("require_database")
def test_real_without_a_defect_project_fails_clearly(api, jira):  # noqa: F811
    jira.settings.jira_defect_project = None
    action = draft(api)
    act(api, action["id"], "approve")
    body = act(api, action["id"], "execute").json()
    assert body["status"] == "failed" and "JIRA_DEFECT_PROJECT" in body["error"]
    assert jira.sent == []


# --- the executor on its own ----------------------------------------------------------


def approved(action_type=ActionType.JIRA_DEFECT, payload=DEFECT) -> ApprovedAction:
    action = PendingAction(
        id=7,
        incident_id=3,
        type=action_type,
        target_system="jira",
        payload=payload,
        status=ActionStatus.APPROVED,
        approved_by="engineer",
    )
    return ApprovedAction.from_action(action)


def test_the_executor_only_runs_approved_jira_defects(jira):
    executor = JiraDefectExecutor(jira.settings, jira)
    with pytest.raises(PermissionError):
        executor.execute({"type": "jira_defect", "payload": DEFECT})  # type: ignore[arg-type]
    with pytest.raises(PermissionError, match="only runs jira_defect"):
        executor.execute(approved(ActionType.WORK_NOTE, {"text": "x"}))
    assert jira.sent == []

    jira.body = {"key": "OTHER-1"}  # an answer from the wrong project is a failure
    with pytest.raises(http.IntegrationError, match="issue key"):
        executor.execute(approved())


def test_helpers():
    assert adf_document("a\n\nb")["content"] == [
        {"type": "paragraph", "content": [{"type": "text", "text": "a"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "b"}]},
    ]
    assert labels(["a b", "incident-intelligence", "!!"]) == ["incident-intelligence", "a-b"]


# --- no other path writes to Jira (or any integration) --------------------------------


def _function_of(tree: ast.AST, target: ast.AST) -> str:
    for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)] + [tree]:
        for fn in ast.walk(cls):
            if isinstance(fn, ast.FunctionDef) and any(n is target for n in ast.walk(fn)):
                prefix = f"{cls.name}." if isinstance(cls, ast.ClassDef) else ""
                return prefix + fn.name
    return "<module>"


def test_only_the_executor_sends_a_write_request():
    """Every request that isn't a GET, in app/: Jira's search and Grafana's
    data source query (reads that use POST) and the Jira executor's create."""
    writes = set()
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = ast.unparse(node.func)
            if not (name.endswith("request_json") or name.endswith("._call")):
                continue
            args = [a for a in node.args if isinstance(a, ast.Constant)]
            method = next(
                (a.value for a in args if a.value in ("POST", "PUT", "PATCH", "DELETE")), None
            )
            if method:
                target = next((a.value for a in args if str(a.value).startswith("/")), "?")
                writes.add(
                    (path.relative_to(APP).as_posix(), _function_of(tree, node), method, target)
                )
    assert writes == {
        ("integrations/adapters/jira/real.py", "JiraCloudAdapter._search", "POST", "/search/jql"),
        ("integrations/adapters/jira/write.py", "JiraDefectExecutor.execute", "POST", "/issue"),
        # Grafana's data source queries are reads sent as POST (OPS-79).
        ("integrations/adapters/grafana/real.py", "GrafanaAdapter._query", "POST", "?"),
        # HubSpot's CRM search is a read sent as POST (OPS-82).
        ("integrations/adapters/crm/hubspot.py", "HubSpotAdapter._search", "POST", "?"),
    }


def test_only_get_executor_builds_the_jira_executor():
    builders = []
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "JiraDefectExecutor":
                builders.append((path.relative_to(APP).as_posix(), _function_of(tree, node)))
    assert builders == [("integrations/actions.py", "get_executor")]
