"""Tests for error groups in the database and the API (OPS-21)."""

import json
import re
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.logs import get_log_file_service
from app.core.config import get_settings
from app.models.incident import Incident
from app.models.log_entry import LogEntry
from app.preprocessing.parsers import detect_parser
from app.services.log_file_service import LogFileService

pytestmark = pytest.mark.usefixtures("require_database")

SAMPLE_DATA = get_settings().sample_data_dir
MANIFEST = json.loads((SAMPLE_DATA / "logs" / "manifest.json").read_text(encoding="utf-8"))
SEED = {
    incident["external_ref"]: incident
    for incident in json.loads(
        (SAMPLE_DATA / "incidents" / "incidents.json").read_text(encoding="utf-8")
    )["incidents"]
}


@pytest.fixture
def api(client: TestClient, db_session: Session, tmp_path: Path) -> TestClient:
    client.app.dependency_overrides[get_log_file_service] = lambda: LogFileService(  # type: ignore[attr-defined]
        db_session, tmp_path / "uploads", 2_000_000
    )
    return client


def time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def create_sample_incident(api: TestClient, db_session: Session, ref: str) -> int:
    """An incident with the same times as the sample incident `ref`."""
    seed = SEED[ref]
    response = api.post(
        "/api/incidents",
        json={
            "title": seed["title"],
            "priority": seed["priority"],
            "affected_system": seed["affected_system"],
            "started_at": seed["started_at"],
        },
    )
    assert response.status_code == 201
    incident_id = response.json()["id"]
    # resolved_at can't be sent when creating; set it directly for the test.
    db_session.get(Incident, incident_id).resolved_at = time(seed.get("resolved_at"))
    db_session.flush()
    return incident_id


def upload_sample_logs(api: TestClient, incident_id: int, ref: str) -> None:
    for file in MANIFEST["incidents"][ref]["files"]:
        path = SAMPLE_DATA / "logs" / file["path"]
        response = api.post(
            f"/api/incidents/{incident_id}/logs",
            files={"file": (path.name, path.read_bytes(), "text/plain")},
        )
        assert response.status_code == 201
        assert response.json()["status"] == "parsed"


def groups_of(api: TestClient, incident_id: int) -> list[dict]:
    response = api.get(f"/api/incidents/{incident_id}/error-groups", params={"limit": 500})
    assert response.status_code == 200
    return response.json()


def expected_from_files(ref: str, pattern: str) -> tuple[int, datetime, datetime]:
    """Count and time range of the planted failure, read straight from the files.

    Independent of the grouping code: parse each file, keep the entries whose
    message matches `pattern`.
    """
    times = []
    for file in MANIFEST["incidents"][ref]["files"]:
        lines = (SAMPLE_DATA / "logs" / file["path"]).read_text(encoding="utf-8").splitlines()
        for entry in detect_parser(lines).parse(lines):
            if re.search(pattern, entry.message):
                times.append(entry.timestamp)
    return len(times), min(times), max(times)


# The planted failure of each incident, as a regular expression on the message.
PLANTED_FAILURES = {
    "INC-10001": r"could not extend file .*No space left on device",
    "INC-10003": r"rendered with currency USD but store \S+ expects INR",
    "INC-10011": r"Could not get JDBC connection: .*Connection is not available",
    "INC-10013": r"Login rejected for .*: invalid signature",
    "INC-10019": r"Warehouse API returned 429 Too Many Requests",
    "INC-10020": r"replay lag",
    "INC-10022": r"Checkout failed for cart .*NullPointerException",
    "INC-10024": r"header truncated",
    "INC-10025": r"Authorisation \S+ timed out after .* waiting for a free acquirer connection",
}


@pytest.mark.parametrize(("ref", "pattern"), PLANTED_FAILURES.items())
def test_planted_failure_is_the_top_group(api, db_session, ref, pattern):
    incident_id = create_sample_incident(api, db_session, ref)
    upload_sample_logs(api, incident_id, ref)

    top = groups_of(api, incident_id)[0]
    count, first, last = expected_from_files(ref, pattern)

    assert top["rank"] == 1
    assert top["is_spike"] is True
    assert top["count"] == count
    assert (time(top["first_seen"]), time(top["last_seen"])) == (first, last)
    # The sample entries really are the planted failure, and point to file + line.
    for entry_id in top["sample_entry_ids"]:
        entry = db_session.get(LogEntry, entry_id)
        assert re.search(pattern, entry.message)
        assert entry.line_no >= 1


def test_every_planted_signature_is_found_in_some_group(api, db_session):
    """Even single-event causes (a BGP drop, one OutOfMemoryError) get a group."""
    for ref in ("INC-10004", "INC-10006", "INC-10015", "INC-10017", "INC-10021"):
        incident_id = create_sample_incident(api, db_session, ref)
        upload_sample_logs(api, incident_id, ref)
        signature = MANIFEST["incidents"][ref]["signature"].lower()
        templates = [group["template"].lower() for group in groups_of(api, incident_id)]
        assert any(signature in template for template in templates), ref


def test_groups_are_recomputed_after_each_upload(api, db_session):
    incident_id = create_sample_incident(api, db_session, "INC-10001")
    files = MANIFEST["incidents"]["INC-10001"]["files"]
    first = SAMPLE_DATA / "logs" / files[0]["path"]  # report-jobs.log (the app)
    api.post(f"/api/incidents/{incident_id}/logs", files={"file": (first.name, first.read_bytes())})
    before = groups_of(api, incident_id)

    second = SAMPLE_DATA / "logs" / files[1]["path"]  # the database server's syslog
    api.post(
        f"/api/incidents/{incident_id}/logs", files={"file": (second.name, second.read_bytes())}
    )
    after = groups_of(api, incident_id)

    assert not any("could not extend file" in group["template"] for group in before)
    assert after[0]["template"].startswith("ERROR: could not extend file")
    assert [group["rank"] for group in after] == list(range(1, len(after) + 1))


def test_incident_without_logs_or_start_time(api):
    response = api.post(
        "/api/incidents",
        json={"title": "No logs yet", "priority": "P3", "affected_system": "Reports"},
    )
    incident_id = response.json()["id"]
    assert groups_of(api, incident_id) == []

    api.post(
        f"/api/incidents/{incident_id}/logs",
        files={
            "file": (
                "a.log",
                b"".join(b"2026-10-02 03:20:4%d ERROR boom %d\n" % (n, n) for n in range(5)),
            )
        },
    )
    [group] = groups_of(api, incident_id)
    assert (group["template"], group["count"], group["is_spike"]) == ("boom <NUM>", 5, False)


def test_limit_and_unknown_incident(api, db_session):
    incident_id = create_sample_incident(api, db_session, "INC-10011")
    upload_sample_logs(api, incident_id, "INC-10011")

    response = api.get(f"/api/incidents/{incident_id}/error-groups", params={"limit": 2})
    assert [group["rank"] for group in response.json()] == [1, 2]
    assert api.get("/api/incidents/999999/error-groups").status_code == 404
    assert api.get(f"/api/incidents/{incident_id}/error-groups?limit=0").status_code == 422
