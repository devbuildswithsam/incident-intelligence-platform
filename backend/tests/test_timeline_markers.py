"""Tests for timeline markers: API, audit events, timeline and evidence (OPS-53)."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_event import AuditEvent
from tests.test_error_grouping import (
    api,  # noqa: F401  (fixture)
    create_sample_incident,
    upload_sample_logs,
)

pytestmark = pytest.mark.usefixtures("require_database")

DEPLOYMENT = {
    "time": "2026-10-02T03:05:00Z",
    "kind": "deployment",
    "title": "Deployed reporting-jobs v4.2",
    "details": "  Pipeline #812, log rotation config included  ",
}


def new_incident(api) -> int:  # noqa: F811
    response = api.post(
        "/api/incidents",
        json={
            "title": "Reporting jobs failing (synthetic)",
            "priority": "P2",
            "affected_system": "reporting",
            "started_at": "2026-10-02T03:10:00Z",
        },
    )
    assert response.status_code == 201
    return response.json()["id"]


def add_marker(api, incident_id: int, **changes) -> dict:  # noqa: F811
    response = api.post(f"/api/incidents/{incident_id}/markers", json={**DEPLOYMENT, **changes})
    assert response.status_code == 201, response.text
    return response.json()


def audit_events(db_session: Session, marker_id: int) -> list[AuditEvent]:
    query = (
        select(AuditEvent)
        .where(AuditEvent.entity_type == "timeline_marker", AuditEvent.entity_id == str(marker_id))
        .order_by(AuditEvent.id)
    )
    return list(db_session.scalars(query))


# --- Adding, listing, deleting -------------------------------------------------------------


def test_add_a_marker_and_list_it(api):  # noqa: F811
    incident_id = new_incident(api)
    marker = add_marker(api, incident_id)

    assert marker["evidence_id"] == f"EV-MRK-{marker['id']}"
    assert marker["incident_id"] == incident_id
    assert marker["kind"] == "deployment"
    assert marker["title"] == "Deployed reporting-jobs v4.2"
    assert marker["details"] == "Pipeline #812, log rotation config included"  # trimmed
    assert marker["created_by"] == "local-engineer"
    assert marker["time"].startswith("2026-10-02T03:05:00")

    later = add_marker(api, incident_id, time="2026-10-02T04:00:00Z", kind="other")
    earlier = add_marker(api, incident_id, time="2026-10-02T02:00:00Z", kind="config_change")
    listed = api.get(f"/api/incidents/{incident_id}/markers").json()
    assert [m["id"] for m in listed] == [earlier["id"], marker["id"], later["id"]]  # time order


def test_adding_and_deleting_are_audited(api, db_session):  # noqa: F811
    incident_id = new_incident(api)
    marker = add_marker(api, incident_id)

    response = api.delete(f"/api/incidents/{incident_id}/markers/{marker['id']}")
    assert response.status_code == 204
    assert api.get(f"/api/incidents/{incident_id}/markers").json() == []

    created, deleted = audit_events(db_session, marker["id"])
    assert created.action == "timeline_marker.created"
    assert created.after["incident_id"] == incident_id
    assert created.after["title"] == DEPLOYMENT["title"]
    assert deleted.action == "timeline_marker.deleted"
    assert deleted.before["title"] == DEPLOYMENT["title"]  # the log keeps what it said
    assert deleted.after is None
    assert created.actor == deleted.actor == "local-engineer"


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"time": "2026-10-02T03:05:00"}, "time"),  # no time zone
        ({"time": "2999-01-01T00:00:00Z"}, "time"),  # in the future
        ({"kind": "rollback"}, "kind"),
        ({"title": "  "}, "title"),
        ({"title": "x" * 201}, "title"),
        ({"details": "x" * 2001}, "details"),
        ({"created_by": "someone else"}, "created_by"),  # not settable
    ],
)
def test_invalid_markers_are_rejected(api, changes, field):  # noqa: F811
    incident_id = new_incident(api)
    response = api.post(f"/api/incidents/{incident_id}/markers", json={**DEPLOYMENT, **changes})
    assert response.status_code == 422
    assert field in str(response.json()["detail"])


def test_blank_details_are_stored_as_none(api):  # noqa: F811
    marker = add_marker(api, new_incident(api), details="   ")
    assert marker["details"] is None


def test_unknown_incident_and_marker_are_not_found(api):  # noqa: F811
    assert api.get("/api/incidents/999999/markers").status_code == 404
    assert api.post("/api/incidents/999999/markers", json=DEPLOYMENT).status_code == 404

    incident_id = new_incident(api)
    assert api.delete(f"/api/incidents/{incident_id}/markers/999999").status_code == 404
    # Another incident's marker can't be deleted through this incident.
    other = add_marker(api, new_incident(api))
    response = api.delete(f"/api/incidents/{incident_id}/markers/{other['id']}")
    assert response.status_code == 404


# --- Timeline, evidence lookup, summary ------------------------------------------------------


def test_marker_shows_in_the_timeline_and_resolves(api):  # noqa: F811
    incident_id = new_incident(api)
    marker = add_marker(api, incident_id)

    timeline = api.get(f"/api/incidents/{incident_id}/timeline").json()
    event = next(e for e in timeline if e["kind"] == "marker")
    assert event["evidence_ids"] == [marker["evidence_id"]]
    assert event["title"].startswith("Deployment: Deployed reporting-jobs v4.2")
    assert "(added by local-engineer)" in event["title"]
    # 03:05, before the incident started at 03:10.
    assert [e["kind"] for e in timeline][:2] == ["marker", "incident_started"]

    found = api.get(f"/api/evidence/{marker['evidence_id']}").json()
    assert found["kind"] == "timeline_marker"
    assert found["incident_id"] == incident_id
    assert found["marker"]["title"] == DEPLOYMENT["title"]

    api.delete(f"/api/incidents/{incident_id}/markers/{marker['id']}")
    assert api.get(f"/api/evidence/{marker['evidence_id']}").status_code == 404


def test_marker_is_cited_in_the_evidence_summary_of_a_sample_incident(api, db_session):  # noqa: F811
    incident_id = create_sample_incident(api, db_session, "INC-10001")
    upload_sample_logs(api, incident_id, "INC-10001")
    marker = add_marker(api, incident_id, details="Approved by li.gupta9@example.com (synthetic)")

    summary = api.get(f"/api/incidents/{incident_id}/evidence-summary").json()
    assert marker["evidence_id"] in summary["evidence_ids"]
    assert f"[{marker['evidence_id']}]" in summary["text"]
    assert "Deployed reporting-jobs v4.2" in summary["text"]
    assert "example.com" not in summary["text"]  # marker text is redacted too
