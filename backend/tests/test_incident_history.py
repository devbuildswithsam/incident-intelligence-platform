"""The incident History includes related records: log files and markers (OPS-54)."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")

LOG = b"".join(b"2026-10-02 03:20:4%d ERROR checkout timeout %d\n" % (n, n) for n in range(5))
MARKER = {
    "time": "2026-10-02T03:05:00Z",
    "kind": "deployment",
    "title": "Deployed checkout v2.14",
}


def history(api: TestClient, incident_id: int) -> list[dict]:  # noqa: F811
    response = api.get(f"/api/incidents/{incident_id}/audit")
    assert response.status_code == 200
    return response.json()


def add_marker(api: TestClient, incident_id: int) -> dict:  # noqa: F811
    response = api.post(f"/api/incidents/{incident_id}/markers", json=MARKER)
    assert response.status_code == 201, response.text
    return response.json()


def test_history_includes_uploads_parse_results_and_markers(api):  # noqa: F811
    incident_id = create_incident(api)
    log_file = upload(api, incident_id, "checkout.log", LOG).json()
    marker = add_marker(api, incident_id)
    assert api.delete(f"/api/incidents/{incident_id}/markers/{marker['id']}").status_code == 204
    api.patch(f"/api/incidents/{incident_id}", json={"priority": "P2"})

    events = history(api, incident_id)

    assert [(e["action"], e["entity_type"]) for e in events] == [
        ("incident.created", "incident"),
        ("log_file.uploaded", "log_file"),
        ("log_file.parsed", "log_file"),
        ("timeline_marker.created", "timeline_marker"),
        ("timeline_marker.deleted", "timeline_marker"),
        ("incident.updated", "incident"),
    ]
    assert events[1]["entity_id"] == str(log_file["id"])
    assert events[1]["after"]["original_name"] == "checkout.log"
    assert events[2]["after"]["entry_count"] == 5
    # The deleted marker is still found: its event remembers what it said.
    assert events[4]["entity_id"] == str(marker["id"])
    assert events[4]["before"]["title"] == "Deployed checkout v2.14"


def test_history_is_in_time_order(api):  # noqa: F811
    incident_id = create_incident(api)
    upload(api, incident_id, "checkout.log", LOG)
    add_marker(api, incident_id)

    events = history(api, incident_id)
    keys = [(datetime.fromisoformat(e["occurred_at"]), e["id"]) for e in events]
    assert keys == sorted(keys)


def test_history_has_no_events_of_other_incidents(api):  # noqa: F811
    mine = create_incident(api, "Mine")
    other = create_incident(api, "Other")
    # The other incident gets a file and a marker; the IDs may clash with
    # nothing here, but the history must only show what belongs to `mine`.
    upload(api, other, "other.log", LOG)
    other_marker = add_marker(api, other)
    api.delete(f"/api/incidents/{other}/markers/{other_marker['id']}")

    assert [e["action"] for e in history(api, mine)] == ["incident.created"]
    assert len(history(api, other)) == 5


def test_history_without_related_records_is_unchanged(api):  # noqa: F811
    incident_id = create_incident(api)

    events = history(api, incident_id)

    assert [e["action"] for e in events] == ["incident.created"]


def test_history_of_unknown_incident_is_404(api):  # noqa: F811
    assert api.get("/api/incidents/999999/audit").status_code == 404


def test_history_includes_investigations_root_causes_and_actions(api):  # noqa: F811
    """P3 records (OPS-32): the investigation, the AI's cause and its status, actions."""
    incident_id = create_incident(api)
    upload(api, incident_id, "checkout.log", LOG)
    other = create_incident(api, "Other incident")
    api.post(f"/api/incidents/{other}/investigations")

    investigation = api.post(f"/api/incidents/{incident_id}/investigations").json()
    [cause] = investigation["root_causes"]
    api.patch(
        f"/api/root-causes/{cause['id']}/status", json={"status": "confirmed", "note": "Seen."}
    )
    [note, _defect] = api.post(f"/api/investigations/{investigation['id']}/draft-actions").json()
    api.post(f"/api/actions/{note['id']}/approve")

    actions = [e["action"] for e in history(api, incident_id)]

    for expected in (
        "investigation.started",
        "root_cause.created",
        "root_cause.status_changed",
        "pending_action.drafted",
        "pending_action.approved",
    ):
        assert expected in actions
    assert actions.count("investigation.started") == 1  # not the other incident's
