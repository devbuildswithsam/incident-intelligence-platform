"""Engineer feedback on reports and validated resolutions (OPS-33)."""

import pytest
from sqlalchemy import select

from app.models.audit_event import AuditEvent
from app.models.investigation import RcaReportRecord
from tests.test_investigations import incident_with_logs, start
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")


@pytest.fixture
def investigation(api):  # noqa: F811
    body = start(api, incident_with_logs(api)).json()
    assert body["status"] == "succeeded", body["error"]
    return body


def rate(api, report_id: int, rating: str, comment: str | None = None):  # noqa: F811
    return api.post(
        f"/api/rca-reports/{report_id}/feedback", json={"rating": rating, "comment": comment}
    )


def confirm(api, cause_id: int):  # noqa: F811
    response = api.patch(
        f"/api/root-causes/{cause_id}/status", json={"status": "confirmed", "note": "Verified."}
    )
    assert response.status_code == 200


# --- feedback ---------------------------------------------------------------------


def test_feedback_is_saved_with_what_was_rated(api, db_session, investigation):  # noqa: F811
    report = investigation["report"]

    response = rate(api, report["id"], "partly", "  Good timeline, wrong cause.  ")

    assert response.status_code == 201
    body = response.json()
    assert body["rating"] == "partly"
    assert body["comment"] == "Good timeline, wrong cause."
    assert (body["prompt_version"], body["model"], body["schema_version"]) == (
        report["prompt_version"],
        report["model"],
        report["schema_version"],
    )
    assert body["incident_id"] == investigation["incident_id"]
    listed = api.get(f"/api/rca-reports/{report['id']}/feedback").json()
    assert [f["id"] for f in listed] == [body["id"]]
    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "report_feedback.created")
    ).one()
    assert event.after["rating"] == "partly"


def test_summary_by_prompt_version(api, db_session, investigation):  # noqa: F811
    report_id = investigation["report"]["id"]
    for rating in ("useful", "useful", "partly", "not_useful"):
        assert rate(api, report_id, rating).status_code == 201
    # Feedback on a report made with another prompt version.
    db_session.get(RcaReportRecord, report_id).prompt_version = "rca_v0"
    db_session.commit()
    rate(api, report_id, "not_useful")

    summary = {row["prompt_version"]: row for row in api.get("/api/feedback/summary").json()}

    assert summary["rca_v2"] == {
        "prompt_version": "rca_v2",
        "useful": 2,
        "partly": 1,
        "not_useful": 1,
        "total": 4,
        "useful_share": 0.5,
    }
    assert summary["rca_v0"]["not_useful"] == 1 and summary["rca_v0"]["total"] == 1


@pytest.mark.parametrize(
    "body",
    [
        {"rating": "great"},
        {"rating": "useful", "comment": "x" * 2001},
        {"rating": "useful", "x": 1},
    ],
)
def test_invalid_feedback(api, investigation, body):  # noqa: F811
    response = api.post(f"/api/rca-reports/{investigation['report']['id']}/feedback", json=body)
    assert response.status_code == 422


def test_feedback_on_unknown_report(api):  # noqa: F811
    assert rate(api, 999_999, "useful").status_code == 404
    assert api.get("/api/rca-reports/999999/feedback").status_code == 404


# --- validated resolution --------------------------------------------------------------


def test_save_and_replace_a_resolution(api, db_session, investigation):  # noqa: F811
    incident_id = investigation["incident_id"]
    [cause] = investigation["root_causes"]
    assert api.get(f"/api/incidents/{incident_id}/resolution").json() is None

    confirm(api, cause["id"])
    first = api.put(
        f"/api/incidents/{incident_id}/resolution",
        json={"text": "Raised the gateway pool to 50.", "root_cause_id": cause["id"]},
    )
    assert first.status_code == 200
    assert first.json()["root_cause_id"] == cause["id"]

    second = api.put(
        f"/api/incidents/{incident_id}/resolution", json={"text": "Pool to 50 and a timeout fix."}
    )
    assert second.json()["id"] == first.json()["id"]  # replaced, not a second one
    assert second.json()["root_cause_id"] is None

    shown = api.get(f"/api/incidents/{incident_id}/resolution").json()
    assert shown["text"] == "Pool to 50 and a timeout fix."
    events = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.action == "validated_resolution.saved")
        .order_by(AuditEvent.id)
    ).all()
    assert events[0].before is None
    assert events[1].before["text"] == "Raised the gateway pool to 50."
    assert events[1].after["text"] == "Pool to 50 and a timeout fix."
    history = [e["action"] for e in api.get(f"/api/incidents/{incident_id}/audit").json()]
    assert "validated_resolution.saved" in history


def test_only_a_confirmed_cause_of_the_incident_can_be_linked(api, investigation):  # noqa: F811
    incident_id = investigation["incident_id"]
    [cause] = investigation["root_causes"]

    suspected = api.put(
        f"/api/incidents/{incident_id}/resolution",
        json={"text": "Restarted it.", "root_cause_id": cause["id"]},
    )
    assert suspected.status_code == 409
    assert "only a confirmed cause" in suspected.json()["detail"]

    confirm(api, cause["id"])
    other = create_incident(api, "Another incident")
    foreign = api.put(
        f"/api/incidents/{other}/resolution",
        json={"text": "Restarted it.", "root_cause_id": cause["id"]},
    )
    assert foreign.status_code == 422


def test_invalid_resolutions(api):  # noqa: F811
    incident_id = create_incident(api)
    assert (
        api.put(f"/api/incidents/{incident_id}/resolution", json={"text": "x"}).status_code == 422
    )
    assert (
        api.put("/api/incidents/999999/resolution", json={"text": "Fixed it."}).status_code == 404
    )
    assert api.get("/api/incidents/999999/resolution").status_code == 404
