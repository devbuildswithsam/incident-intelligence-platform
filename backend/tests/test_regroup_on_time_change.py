"""Error groups follow the incident window when its times change (OPS-52).

INC-10001's planted failure ("No space left on device") is a spike: it starts
after the incident's start. Moving the window changes what counts as "before"
and "during", so the spike flag and the counts must change with it.
"""

from datetime import datetime, timedelta

import pytest

from tests.test_error_grouping import (
    api,  # noqa: F401  (fixture)
    create_sample_incident,
    groups_of,
    upload_sample_logs,
)

pytestmark = pytest.mark.usefixtures("require_database")

REF = "INC-10001"
DISK_FULL = "No space left on device"


def disk_full_group(groups: list[dict]) -> dict:
    return next(g for g in groups if DISK_FULL in g["template"])


def iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def patch(api, incident_id: int, **changes) -> dict:  # noqa: F811
    response = api.patch(f"/api/incidents/{incident_id}", json=changes)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def incident(api, db_session):  # noqa: F811
    incident_id = create_sample_incident(api, db_session, REF)
    upload_sample_logs(api, incident_id, REF)
    return incident_id


def test_moving_the_window_past_the_errors_removes_the_spike(api, incident):  # noqa: F811
    original = api.get(f"/api/incidents/{incident}").json()
    before = disk_full_group(groups_of(api, incident))
    assert before["is_spike"] is True
    assert before["count_during"] > 0

    # Start the incident after the last disk-full error: they all become "before".
    last_seen = datetime.fromisoformat(before["last_seen"])
    start = last_seen + timedelta(minutes=1)
    patch(api, incident, started_at=iso(start), resolved_at=iso(start + timedelta(minutes=30)))

    moved = disk_full_group(groups_of(api, incident))
    assert moved["is_spike"] is False
    assert moved["count_during"] == 0
    assert moved["count_before"] == before["count"]
    assert moved["count"] == before["count"]  # same errors, only the window moved
    assert moved["evidence_id"] == before["evidence_id"]  # and the same stable ID

    # Back to the original window: the spike and the counts return.
    patch(api, incident, started_at=original["started_at"], resolved_at=original["resolved_at"])
    restored = disk_full_group(groups_of(api, incident))
    for field in ("is_spike", "count_before", "count_during", "count", "rank"):
        assert restored[field] == before[field], field


def test_an_earlier_resolve_time_shrinks_the_during_count(api, incident):  # noqa: F811
    before = disk_full_group(groups_of(api, incident))
    first_seen = datetime.fromisoformat(before["first_seen"])

    # Resolved right after the first disk-full error: later ones are no longer "during".
    patch(api, incident, resolved_at=iso(first_seen + timedelta(seconds=1)))

    after = disk_full_group(groups_of(api, incident))
    assert 0 < after["count_during"] < before["count_during"]
    assert after["count_before"] == before["count_before"]


def test_resolving_or_reopening_by_status_regroups(api, incident):  # noqa: F811
    # create_sample_incident sets resolved_at directly; reopening clears it.
    ids = {g["id"] for g in groups_of(api, incident)}
    reopened = patch(api, incident, status="In Progress")
    assert reopened["resolved_at"] is None
    after_reopen = {g["id"] for g in groups_of(api, incident)}
    assert after_reopen.isdisjoint(ids)  # recomputed: new rows

    resolved = patch(api, incident, status="Resolved")
    assert resolved["resolved_at"] is not None
    assert {g["id"] for g in groups_of(api, incident)}.isdisjoint(after_reopen)


def test_changes_that_keep_the_window_do_not_regroup(api, incident):  # noqa: F811
    groups = groups_of(api, incident)
    current = api.get(f"/api/incidents/{incident}").json()

    patch(api, incident, title="Reporting jobs failing (renamed)", priority="P1")
    patch(api, incident, detected_at=current["started_at"])  # not part of the window
    patch(api, incident, started_at=current["started_at"])  # sent, but the same time

    assert groups_of(api, incident) == groups  # same rows, same ids


def test_an_incident_without_logs_can_change_its_times(api):  # noqa: F811
    created = api.post(
        "/api/incidents",
        json={
            "title": "Queue backlog (synthetic)",
            "priority": "P3",
            "affected_system": "orders",
            "started_at": "2026-10-02T03:10:00Z",
        },
    ).json()

    patch(api, created["id"], started_at="2026-10-02T02:00:00Z")

    assert groups_of(api, created["id"]) == []
