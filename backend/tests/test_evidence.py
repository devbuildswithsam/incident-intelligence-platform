"""Tests for evidence lookup, timelines and evidence summaries via the API (OPS-22)."""

import re
from datetime import datetime

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.preprocessing.grouping import fingerprint
from tests.test_error_grouping import (
    MANIFEST,
    SAMPLE_DATA,
    api,  # noqa: F401  (fixture)
    create_sample_incident,
    upload_sample_logs,
)

pytestmark = pytest.mark.usefixtures("require_database")

MAX_CHARS = get_settings().evidence_summary_max_chars
# Planted fake personal data (see sample_data/README.md): none may reach a summary.
PLANTED_PII = re.compile(
    r"@example\.com|@abc-tech\.example|\+1-555-01\d\d|tok_fake_|eyJ"
    r"|4111111111111111|5555555555554444|4012888888881881|6011111111111117|378282246310005"
)


@pytest.mark.parametrize("ref", list(MANIFEST["incidents"]))
def test_every_sample_incident_has_a_timeline_and_a_resolvable_summary(api, db_session, ref):  # noqa: F811
    incident_id = create_sample_incident(api, db_session, ref)
    upload_sample_logs(api, incident_id, ref)

    timeline = api.get(f"/api/incidents/{incident_id}/timeline").json()
    kinds = [event["kind"] for event in timeline]
    assert "incident_started" in kinds
    assert "error_first_seen" in kinds
    times = [datetime.fromisoformat(event["time"]) for event in timeline]
    assert times == sorted(times)  # compared as times: as text, "...00Z" sorts after "...00.8Z"

    summary = api.get(f"/api/incidents/{incident_id}/evidence-summary").json()
    assert summary["size_chars"] == len(summary["text"]) <= MAX_CHARS
    assert summary["max_chars"] == MAX_CHARS
    assert not PLANTED_PII.search(summary["text"])
    assert summary["evidence_ids"]

    # Every ID in the summary and the timeline opens, and belongs to this incident.
    timeline_ids = {i for event in timeline for i in event["evidence_ids"]}
    for evidence_id in set(summary["evidence_ids"]) | timeline_ids:
        response = api.get(f"/api/evidence/{evidence_id}")
        assert response.status_code == 200, evidence_id
        assert response.json()["incident_id"] == incident_id


def test_resolved_records(api, db_session):  # noqa: F811
    incident_id = create_sample_incident(api, db_session, "INC-10001")
    upload_sample_logs(api, incident_id, "INC-10001")
    summary = api.get(f"/api/incidents/{incident_id}/evidence-summary").json()
    top = summary["data"]["error_groups"][0]

    group = api.get(f"/api/evidence/{top['evidence_id']}").json()
    assert group["kind"] == "error_group"
    assert group["log_entry"] is None
    assert group["error_group"]["evidence_id"] == top["evidence_id"]
    assert group["error_group"]["template"].startswith("ERROR: could not extend file")

    entry = api.get(f"/api/evidence/{top['samples'][0]['evidence_id']}").json()
    assert entry["kind"] == "log_entry"
    record = entry["log_entry"]
    assert record["file_name"] == "rpt-db-02-syslog.log"
    assert "No space left on device" in record["message"]
    assert record["raw"].endswith(record["message"])  # the original line, for engineers


def test_a_line_inside_a_stack_trace_resolves_to_its_entry(api, db_session):  # noqa: F811
    incident_id = create_sample_incident(api, db_session, "INC-10001")
    upload_sample_logs(api, incident_id, "INC-10001")
    summary = api.get(f"/api/incidents/{incident_id}/evidence-summary").json()
    export = next(g for g in summary["data"]["error_groups"] if "Report export" in g["template"])
    sample_id = export["samples"][0]["evidence_id"]  # an entry with a Java stack trace
    file_id, line = map(int, sample_id.removeprefix("EV-LOG-").split(":"))

    record = api.get(f"/api/evidence/EV-LOG-{file_id}:{line + 2}").json()
    assert record["evidence_id"] == f"EV-LOG-{file_id}:{line + 2}"
    assert record["log_entry"]["line_no"] == line
    assert record["log_entry"]["end_line_no"] >= line + 2
    assert record["log_entry"]["stack_trace"].startswith("java.io.IOException")


def test_change_markers_found_in_logs(api, db_session):  # noqa: F811
    incident_id = create_sample_incident(api, db_session, "INC-10001")
    upload_sample_logs(api, incident_id, "INC-10001")
    changes = [
        event
        for event in api.get(f"/api/incidents/{incident_id}/timeline").json()
        if event["kind"] == "change"
    ]
    assert [("disabled" in c["title"], "re-enabled" in c["title"]) for c in changes] == [
        (True, False),
        (False, True),
    ]
    # Not the "deploy" user's routine logins and cron jobs.
    assert all("User deploy" not in c["title"] for c in changes)


def test_group_ids_survive_recomputing(api, db_session):  # noqa: F811
    """Uploading another file rebuilds the groups; earlier IDs still resolve."""
    incident_id = create_sample_incident(api, db_session, "INC-10011")
    files = MANIFEST["incidents"]["INC-10011"]["files"]
    first = SAMPLE_DATA / "logs" / files[0]["path"]
    api.post(f"/api/incidents/{incident_id}/logs", files={"file": (first.name, first.read_bytes())})
    before = api.get(f"/api/incidents/{incident_id}/error-groups").json()

    second = SAMPLE_DATA / "logs" / files[1]["path"]
    api.post(
        f"/api/incidents/{incident_id}/logs", files={"file": (second.name, second.read_bytes())}
    )

    for group in before:
        response = api.get(f"/api/evidence/{group['evidence_id']}")
        assert response.status_code == 200
        assert response.json()["error_group"]["template"] == group["template"]
        assert response.json()["error_group"]["id"] != group["id"]  # new rows, same ID


def test_incident_without_logs(api):  # noqa: F811
    incident_id = api.post(
        "/api/incidents",
        json={"title": "Nothing uploaded yet", "priority": "P4", "affected_system": "Reports"},
    ).json()["id"]

    assert api.get(f"/api/incidents/{incident_id}/timeline").json() == []
    summary = api.get(f"/api/incidents/{incident_id}/evidence-summary").json()
    assert "no errors found" in summary["text"]
    assert summary["evidence_ids"] == []


@pytest.mark.parametrize(
    ("evidence_id", "status"),
    [
        ("EV-LOG-999999:1", 404),
        ("EV-GRP-999999-aaaaaaaaaaaa", 404),
        ("EV-LOG-12", 422),
        ("not-an-id", 422),
        ("EV-DOC-1", 422),
    ],
)
def test_unknown_or_malformed_ids(api, evidence_id, status):  # noqa: F811
    response = api.get(f"/api/evidence/{evidence_id}")
    assert response.status_code == status


def test_unknown_incident(api):  # noqa: F811
    assert api.get("/api/incidents/999999/timeline").status_code == 404
    assert api.get("/api/incidents/999999/evidence-summary").status_code == 404


def test_sql_fingerprint_matches_python(db_session):
    """Migration 0007 fills fingerprints with SQL: it must match the Python one."""
    cases = [("Card <NUM> timed out", "pos", "ERROR"), ("café ✓ <ID>", None, None)]
    for template, service, level in cases:
        sql = db_session.execute(
            text(
                "SELECT left(encode(sha256(convert_to(:t || chr(31) || coalesce(:s, '') "
                "|| chr(31) || coalesce(:l, ''), 'UTF8')), 'hex'), 12)"
            ),
            {"t": template, "s": service, "l": level},
        ).scalar()
        assert sql == fingerprint(template, service, level)
