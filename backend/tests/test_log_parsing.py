"""Tests for parsing uploaded log files into log_entries (OPS-19)."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.logs import get_log_file_service
from app.core.config import get_settings
from app.models.log_entry import LogEntry
from app.models.log_file import LogFileStatus
from app.preprocessing.parsers import ParsedEntry
from app.repositories.log_entry_repository import LogEntryRepository
from app.services import log_parsing_service
from app.services.audit_service import AuditService
from app.services.log_file_service import LogFileService
from app.services.log_parsing_service import LogParsingService, to_row

pytestmark = pytest.mark.usefixtures("require_database")

SAMPLE_LOGS = get_settings().sample_data_dir / "logs"
MANIFEST = json.loads((SAMPLE_LOGS / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture
def upload_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


@pytest.fixture
def api(client: TestClient, db_session: Session, upload_dir: Path) -> TestClient:
    client.app.dependency_overrides[get_log_file_service] = lambda: LogFileService(  # type: ignore[attr-defined]
        db_session, upload_dir, 2_000_000
    )
    return client


def create_incident(api: TestClient) -> int:
    response = api.post(
        "/api/incidents",
        json={"title": "Payments failing", "priority": "P1", "affected_system": "Payments"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def upload(api: TestClient, incident_id: int, name: str, content: bytes) -> dict:
    response = api.post(
        f"/api/incidents/{incident_id}/logs", files={"file": (name, content, "text/plain")}
    )
    assert response.status_code == 201, response.text
    return response.json()


def entries_of(db_session: Session, log_file_id: int) -> list[LogEntry]:
    return LogEntryRepository(db_session).list_for_file(log_file_id, limit=10_000)


def test_upload_parses_a_text_log_with_stack_traces(api, db_session):
    incident_id = create_incident(api)
    content = (SAMPLE_LOGS / "INC-10025" / "payment-gateway.log").read_bytes()

    body = upload(api, incident_id, "payment-gateway.log", content)

    assert body["status"] == "parsed"
    assert body["format"] == "text"
    assert body["parse_error"] is None
    entries = entries_of(db_session, body["id"])
    assert len(entries) == body["entry_count"]

    # Each entry points back to its lines, and its raw text is exactly those lines.
    lines = content.decode().split("\n")
    for entry in entries:
        assert entry.log_file_id == body["id"]
        assert entry.raw == "\n".join(lines[entry.line_no - 1 : entry.end_line_no])
    with_stack = [entry for entry in entries if entry.stack_trace]
    assert with_stack
    assert all(entry.end_line_no > entry.line_no for entry in with_stack)
    assert all(entry.level == "ERROR" for entry in with_stack)


def test_every_sample_log_parses_with_the_right_format(api, db_session):
    incident_id = create_incident(api)
    for incident in MANIFEST["incidents"].values():
        for file in incident["files"]:
            content = (SAMPLE_LOGS / file["path"]).read_bytes()
            body = upload(api, incident_id, Path(file["path"]).name, content)

            assert (body["status"], body["format"]) == ("parsed", file["format"]), file["path"]
            starts = {entry.line_no for entry in entries_of(db_session, body["id"])}
            assert set(file["key_lines"]) <= starts, file["path"]


def test_jsonl_entry_fields_are_stored(api, db_session):
    incident_id = create_incident(api)
    line = {
        "timestamp": "2026-11-28T10:04:56.547Z",
        "level": "ERROR",
        "service": "pos",
        "host": "pos-01",
        "trace_id": "t-1",
        "request_id": "r-1",
        "message": "Payment declined",
        "terminal": "S114-T03",
        "odd": "nul\u0000here",  # PostgreSQL can't store NUL characters
        "ratio": float("nan"),  # nor NaN in JSON
    }
    content = (json.dumps(line) + "\n").encode()

    body = upload(api, incident_id, "pos.jsonl", content)

    [entry] = entries_of(db_session, body["id"])
    assert entry.level == "ERROR"
    assert (entry.service, entry.host, entry.trace_id) == ("pos", "pos-01", "t-1")
    assert entry.timestamp.isoformat() == "2026-11-28T10:04:56.547000+00:00"
    assert entry.attributes == {"terminal": "S114-T03", "odd": "nulhere", "ratio": "nan"}


def test_unknown_format_falls_back_to_raw(api, db_session):
    incident_id = create_incident(api)
    body = upload(api, incident_id, "notes.txt", b"first line\n\nthird line\n")

    assert (body["status"], body["format"], body["entry_count"]) == ("parsed", "raw", 2)
    assert [(e.line_no, e.message) for e in entries_of(db_session, body["id"])] == [
        (1, "first line"),
        (3, "third line"),
    ]


def test_long_values_are_clipped_to_the_column_size():
    row = to_row(1, ParsedEntry(line_no=1, raw="x", host="h" * 500, trace_id="t" * 500))
    assert len(row["host"]) == 200
    assert len(row["trace_id"]) == 100


def test_parsing_audit_event(api, db_session):
    incident_id = create_incident(api)
    body = upload(api, incident_id, "a.log", b"2026-10-02 03:20:41 ERROR boom secret=1\n")

    _, parsed = AuditService(db_session).history("log_file", body["id"])
    assert parsed.action == "log_file.parsed"
    assert parsed.after == {"status": "parsed", "format": "text", "entry_count": 1}
    assert "boom" not in str(parsed.after)  # never the log's content


def test_a_parsing_failure_keeps_the_file(api, db_session, upload_dir, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("parser exploded")

    incident_id = create_incident(api)
    # The first batch is stored, then parsing breaks: nothing half-done may remain.
    monkeypatch.setattr(log_parsing_service, "BATCH_SIZE", 2)
    original = LogEntryRepository.add_many
    calls = []

    def add_then_break(self, rows):
        calls.append(len(rows))
        if len(calls) > 1:
            broken()
        original(self, rows)

    monkeypatch.setattr(LogEntryRepository, "add_many", add_then_break)
    content = b"".join(b"2026-10-02 03:20:4%d INFO line %d\n" % (n, n) for n in range(5))

    body = upload(api, incident_id, "app.log", content)

    assert body["status"] == LogFileStatus.FAILED
    assert body["parse_error"] == "RuntimeError: parser exploded"
    assert body["format"] is None
    assert body["entry_count"] is None
    assert entries_of(db_session, body["id"]) == []  # the first batch was rolled back
    # The upload itself is kept: listed, downloadable, and audited.
    assert [f["status"] for f in api.get(f"/api/incidents/{incident_id}/logs").json()] == ["failed"]
    download = api.get(f"/api/incidents/{incident_id}/logs/{body['id']}/download")
    assert download.content == content
    actions = [e.action for e in AuditService(db_session).history("log_file", body["id"])]
    assert actions == ["log_file.uploaded", "log_file.parse_failed"]


def test_parsing_again_replaces_the_entries(api, db_session, upload_dir):
    incident_id = create_incident(api)
    body = upload(api, incident_id, "a.log", b"2026-10-02 03:20:41 INFO one\n")
    service = LogFileService(db_session, upload_dir, 2_000_000)
    log_file = service.get(incident_id, body["id"])

    LogParsingService(db_session).parse(log_file, service.path_of(log_file))

    assert len(entries_of(db_session, body["id"])) == 1
    assert log_file.entry_count == 1
