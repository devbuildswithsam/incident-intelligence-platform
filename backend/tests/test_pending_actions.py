"""Pending actions with approval (OPS-31): nothing is executed without approval."""

import ast
from pathlib import Path

import pytest
from sqlalchemy import select

from app.integrations import actions as actions_module
from app.integrations.actions import ApprovedAction, MockActionExecutor, NotApproved
from app.models.audit_event import AuditEvent
from app.models.pending_action import ActionStatus, ActionType, PendingAction
from app.services.root_cause_service import AI_ACTOR
from tests.test_investigations import incident_with_logs, scripted, start  # noqa: F401
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload_dir,  # noqa: F401  (fixture)
)

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def executor(monkeypatch):
    """A fresh mock executor, to see exactly what was executed."""
    mock = MockActionExecutor()
    monkeypatch.setattr(actions_module, "_mock", mock)
    return mock


@pytest.fixture
def drafts(api):  # noqa: F811
    investigation = start(api, incident_with_logs(api)).json()
    assert investigation["status"] == "succeeded", investigation["error"]
    response = api.post(f"/api/investigations/{investigation['id']}/draft-actions")
    assert response.status_code == 201, response.json()
    return {a["type"]: a for a in response.json()}


def act(api, action_id: int, verb: str, **json):  # noqa: F811
    return api.post(f"/api/actions/{action_id}/{verb}", json=json or None)


def audit_actions(db_session, action_id: int) -> list[str]:
    events = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.entity_type == "pending_action", AuditEvent.entity_id == str(action_id))
        .order_by(AuditEvent.id)
    )
    return [e.action for e in events]


# --- drafting -------------------------------------------------------------------


def test_the_ai_drafts_a_work_note_and_a_defect(drafts):
    note, defect = drafts["work_note"], drafts["jira_defect"]
    assert note["status"] == defect["status"] == "draft"
    assert note["created_by"] == defect["created_by"] == AI_ACTOR
    assert (note["target_system"], defect["target_system"]) == ("itsm", "jira")
    assert "suspected, not confirmed" in note["payload"]["text"]
    assert "Mock suspected cause (suspected, confidence low)" in note["payload"]["text"]
    assert defect["payload"]["summary"].startswith("[INC-")
    assert "Suspected causes (not confirmed):" in defect["payload"]["description"]
    assert defect["payload"]["labels"] == ["incident-intelligence", "ai-draft"]


def test_drafting_needs_a_report(api, scripted):  # noqa: F811
    scripted("{}", "{}")  # invalid twice: the investigation fails, no report
    investigation = start(api, incident_with_logs(api)).json()
    assert investigation["status"] == "failed"

    response = api.post(f"/api/investigations/{investigation['id']}/draft-actions")

    assert response.status_code == 409
    assert api.post("/api/investigations/999999/draft-actions").status_code == 404


def test_nothing_is_drafted_from_a_report_without_ai_analysis(api):  # noqa: F811
    """OPS-62: no evidence, no AI analysis, so nothing to put in a work note."""
    investigation = start(api, create_incident(api)).json()
    assert investigation["report"]["model"] == "evidence-check"

    response = api.post(f"/api/investigations/{investigation['id']}/draft-actions")

    assert response.status_code == 409
    assert "no AI analysis" in response.json()["detail"]


# --- the done-when path: edit, approve, execute ---------------------------------------


def test_a_work_note_is_edited_approved_and_executed(api, db_session, drafts, executor):  # noqa: F811
    note = drafts["work_note"]

    edited = api.patch(f"/api/actions/{note['id']}", json={"payload": {"text": "Checked: pool."}})
    assert edited.status_code == 200
    assert edited.json()["payload"] == {"text": "Checked: pool."}

    approved = act(api, note["id"], "approve").json()
    assert approved["status"] == "approved" and approved["approved_by"]

    executed = act(api, note["id"], "execute")
    assert executed.status_code == 200
    body = executed.json()
    assert body["status"] == "executed"
    assert body["executor"] == "mock"
    assert body["result"]["external_ref"] == f"MOCK-WN-{note['id']}"
    assert [a.payload for a in executor.executed] == [{"text": "Checked: pool."}]

    assert audit_actions(db_session, note["id"]) == [
        "pending_action.drafted",
        "pending_action.edited",
        "pending_action.approved",
        "pending_action.executed",
    ]


def test_executing_a_draft_fails(api, drafts, executor):  # noqa: F811
    note = drafts["work_note"]

    response = act(api, note["id"], "execute")

    assert response.status_code == 409
    assert "only approved actions can be executed" in response.json()["detail"]
    assert executor.executed == []
    assert api.get(f"/api/actions/{note['id']}").json()["status"] == "draft"


@pytest.mark.parametrize("final", ["rejected", "executed"])
def test_no_second_execution_and_nothing_after_rejection(api, drafts, executor, final):  # noqa: F811
    note = drafts["work_note"]
    if final == "rejected":
        act(api, note["id"], "reject", note="Not needed.")
    else:
        act(api, note["id"], "approve")
        act(api, note["id"], "execute")

    assert act(api, note["id"], "execute").status_code == 409
    assert act(api, note["id"], "approve").status_code == 409
    assert (
        api.patch(f"/api/actions/{note['id']}", json={"payload": {"text": "x"}}).status_code == 409
    )
    assert len(executor.executed) == (1 if final == "executed" else 0)


def test_approved_actions_can_still_be_rejected(api, db_session, drafts):  # noqa: F811
    defect = drafts["jira_defect"]
    act(api, defect["id"], "approve")

    body = act(api, defect["id"], "reject", note="Duplicate of DEF-12.").json()

    assert body["status"] == "rejected"
    assert body["rejection_note"] == "Duplicate of DEF-12."
    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "pending_action.rejected")
    ).one()
    assert (event.before["status"], event.after["status"]) == ("approved", "rejected")
    assert event.note == "Duplicate of DEF-12."


def test_a_failing_executor_marks_the_action_failed(api, db_session, drafts, monkeypatch):  # noqa: F811
    class Down:
        name = "down"

        def execute(self, action):
            raise ConnectionError("ITSM unreachable")

    monkeypatch.setattr(actions_module, "_mock", Down())
    note = drafts["work_note"]
    act(api, note["id"], "approve")

    body = act(api, note["id"], "execute").json()

    assert body["status"] == "failed"
    assert body["error"] == "ConnectionError: ITSM unreachable"
    assert audit_actions(db_session, note["id"])[-1] == "pending_action.failed"


# --- payloads -------------------------------------------------------------------------


def test_edits_are_checked_against_the_type(api, drafts):  # noqa: F811
    defect = drafts["jira_defect"]
    bad = api.patch(f"/api/actions/{defect['id']}", json={"payload": {"text": "wrong shape"}})
    assert bad.status_code == 422
    assert bad.json()["detail"][0]["loc"][-1].startswith("payload.")


def test_engineers_can_draft_an_incident_update(api, executor):  # noqa: F811
    incident_id = create_incident(api)
    response = api.post(
        f"/api/incidents/{incident_id}/actions",
        json={"type": "incident_update", "payload": {"status": "Resolved", "note": "Fixed."}},
    )
    assert response.status_code == 201
    action = response.json()
    assert action["status"] == "draft" and action["target_system"] == "itsm"

    empty = api.post(
        f"/api/incidents/{incident_id}/actions", json={"type": "incident_update", "payload": {}}
    )
    assert empty.status_code == 422

    listed = api.get(f"/api/incidents/{incident_id}/actions").json()
    assert [a["id"] for a in listed] == [action["id"]]


# --- the approval can't be bypassed ------------------------------------------------------


def test_an_approved_action_cannot_be_built_by_hand():
    with pytest.raises(NotApproved):
        ApprovedAction(1, 1, ActionType.WORK_NOTE, "itsm", {"text": "x"}, "someone")


@pytest.mark.parametrize("status", [s for s in ActionStatus if s != ActionStatus.APPROVED])
def test_only_an_approved_action_converts(status):
    action = PendingAction(
        id=1,
        incident_id=1,
        type=ActionType.WORK_NOTE,
        target_system="itsm",
        payload={"text": "x"},
        status=status,
        approved_by="someone",
    )
    with pytest.raises(NotApproved):
        ApprovedAction.from_action(action)


def test_only_the_action_service_calls_an_executor():
    """`.execute(` on an executor appears in app/services/action_service.py only."""
    callers = []
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "execute"
                and "executor" in ast.unparse(node.func.value)
            ):
                callers.append(path.relative_to(APP).as_posix())
    assert callers == ["services/action_service.py"]


def test_unknown_actions(api):  # noqa: F811
    assert api.get("/api/actions/999999").status_code == 404
    assert act(api, 999_999, "execute").status_code == 404
    assert api.get("/api/incidents/999999/actions").status_code == 404
