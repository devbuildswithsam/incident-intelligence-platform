"""Root causes and their human-controlled status (OPS-30)."""

import ast
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.ai.providers.base import StructuredRequest
from app.ai.providers.mock import mock_rca_answer
from app.core.config import get_settings
from app.models.audit_event import AuditEvent
from app.models.root_cause import RootCause, RootCauseSource, RootCauseStatus
from app.services.root_cause_service import (
    AI_ACTOR,
    ALLOWED,
    AiStatusRefused,
    RootCauseService,
)
from tests.test_investigations import LOG, incident_with_logs, scripted, start  # noqa: F401
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload_dir,  # noqa: F401  (fixture)
)

APP = Path(__file__).resolve().parents[1] / "app"
S = RootCauseStatus


@pytest.fixture
def cause(api, db_session):  # noqa: F811
    """A suspected root cause proposed by an investigation (the mock provider)."""
    body = start(api, incident_with_logs(api)).json()
    assert body["status"] == "succeeded", body["error"]
    [proposed] = body["root_causes"]
    return proposed


def patch(api, cause_id: int, status: str, note: str | None = None):  # noqa: F811
    payload = {"status": status} if note is None else {"status": status, "note": note}
    return api.patch(f"/api/root-causes/{cause_id}/status", json=payload)


# --- the AI's causes ----------------------------------------------------------


def test_an_investigation_creates_suspected_root_causes(api, db_session, cause):  # noqa: F811
    assert cause["status"] == "suspected"
    assert cause["source"] == "ai"
    assert cause["created_by"] == AI_ACTOR
    assert cause["title"] == "Mock suspected cause"
    assert cause["evidence_ids"] and cause["unsupported"] is False
    assert cause["report_index"] == 0

    listed = api.get(f"/api/incidents/{cause['incident_id']}/root-causes").json()
    assert [c["id"] for c in listed] == [cause["id"]]
    created = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "root_cause.created")
    ).one()
    assert created.actor == AI_ACTOR
    assert created.after["status"] == "suspected"


def test_unsupported_causes_are_marked(api, scripted, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "investigation_second_pass", False)  # no second try
    answer = json.loads(mock_rca_answer(StructuredRequest([], {}, "x")))
    answer["suspected_causes"] = [
        {"title": "Invented cause", "explanation": "No evidence.", "confidence": "high"}
    ]
    scripted(json.dumps(answer))

    body = start(api, incident_with_logs(api)).json()

    [cause] = body["root_causes"]
    assert cause["unsupported"] is True
    assert cause["status"] == "suspected"
    assert cause["confidence"] == "high"


def test_the_service_refuses_an_ai_cause_that_is_not_suspected(db_session, api):  # noqa: F811
    incident_id = create_incident(api)
    service = RootCauseService(db_session)
    for status in (S.CONFIRMED, S.UNDER_INVESTIGATION, S.REJECTED):
        with pytest.raises(AiStatusRefused):
            service._add(
                RootCause(
                    incident_id=incident_id,
                    title="x",
                    description="x",
                    source=RootCauseSource.AI,
                    status=status,
                    created_by=AI_ACTOR,
                )
            )


def test_a_retried_report_step_adds_no_duplicates(api, db_session, cause):  # noqa: F811
    again = RootCauseService(db_session).create_from_report(
        cause["incident_id"],
        cause["investigation_id"],
        [{"title": "Another", "explanation": "x", "confidence": "low"}],
        set(),
    )
    assert again == []
    assert len(db_session.scalars(select(RootCause)).all()) == 1


def test_no_code_outside_the_service_sets_a_root_cause_status():
    """Only root_cause_service.py writes RootCause.status (`.status = ...`)."""
    writers = []
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets = node.targets if isinstance(node, ast.Assign) else []
            for target in targets:
                if isinstance(target, ast.Attribute) and target.attr == "status":
                    owner = ast.unparse(target.value)
                    if "cause" in owner:
                        where = path.relative_to(APP).as_posix()
                        writers.append(f"{where}: {ast.unparse(target)}")
    assert writers == ["services/root_cause_service.py: cause.status"]


def test_the_ai_never_uses_a_status_other_than_suspected():
    """No module under app/ai or app/jobs mentions a status an engineer decides."""
    for folder in ("ai", "jobs"):
        for path in (APP / folder).rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            for name in ("CONFIRMED", "REJECTED", "UNDER_INVESTIGATION"):
                assert f"RootCauseStatus.{name}" not in source, path


# --- engineers change the status ----------------------------------------------------


def test_allowed_transitions(api, cause):  # noqa: F811
    steps = [
        ("under_investigation", None),
        ("suspected", None),
        ("confirmed", "Pool size 10 vs 300 concurrent requests; fixed in INC change."),
        ("under_investigation", "Reopened: errors are back."),
        ("rejected", "Not the pool after all."),
        ("under_investigation", None),
    ]
    for status, note in steps:
        response = patch(api, cause["id"], status, note)
        assert response.status_code == 200, (status, response.json())
        body = response.json()
        assert body["status"] == status
        assert body["status_note"] == note
        assert body["status_changed_by"] and body["status_changed_at"]


@pytest.mark.parametrize(
    ("start_status", "target"),
    [
        ("confirmed", "suspected"),
        ("confirmed", "rejected"),
        ("rejected", "suspected"),
        ("rejected", "confirmed"),
    ],
)
def test_blocked_transitions(api, cause, start_status, target):  # noqa: F811
    assert patch(api, cause["id"], start_status, "Decided.").status_code == 200

    response = patch(api, cause["id"], target, "Change of mind.")

    assert response.status_code == 409
    assert "can't become" in response.json()["detail"]


def test_same_status_is_rejected(api, cause):  # noqa: F811
    response = patch(api, cause["id"], "suspected")
    assert response.status_code == 409
    assert "already suspected" in response.json()["detail"]


@pytest.mark.parametrize("note", [None, "", "   "])
@pytest.mark.parametrize("status", ["confirmed", "rejected"])
def test_confirmed_and_rejected_need_a_note(api, cause, status, note):  # noqa: F811
    response = patch(api, cause["id"], status, note)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "note"
    assert api.get(f"/api/root-causes/{cause['id']}").json()["status"] == "suspected"


def test_every_status_change_is_audited(api, db_session, cause):  # noqa: F811
    patch(api, cause["id"], "under_investigation")
    patch(api, cause["id"], "confirmed", "Matches the deployment at 03:18.")

    events = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.action == "root_cause.status_changed")
        .order_by(AuditEvent.id)
    ).all()
    assert [(e.before["status"], e.after["status"]) for e in events] == [
        ("suspected", "under_investigation"),
        ("under_investigation", "confirmed"),
    ]
    assert events[1].note == "Matches the deployment at 03:18."
    assert all(e.entity_id == str(cause["id"]) and e.actor for e in events)
    assert all(e.after["incident_id"] == cause["incident_id"] for e in events)


def test_invalid_requests(api, cause):  # noqa: F811
    assert patch(api, 999_999, "confirmed", "x").status_code == 404
    assert patch(api, cause["id"], "fixed").status_code == 422
    extra = api.patch(
        f"/api/root-causes/{cause['id']}/status", json={"status": "suspected", "source": "ai"}
    )
    assert extra.status_code == 422
    assert api.get("/api/incidents/999999/root-causes").status_code == 404


def test_the_transition_table_has_every_status():
    assert set(ALLOWED) == set(S)
    assert all(target != origin for origin, targets in ALLOWED.items() for target in targets)
