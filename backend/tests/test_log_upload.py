"""Tests for log file upload, list and download (OPS-18).

Uploaded files go to a temporary folder per test (pytest's tmp_path), and the
database changes are rolled back, so nothing is left behind.
"""

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.logs import get_log_file_service
from app.core.config import get_settings
from app.services.audit_service import AuditService
from app.services.log_file_service import LogFileService, safe_display_name

pytestmark = pytest.mark.usefixtures("require_database")

SAMPLE_LOGS = get_settings().sample_data_dir / "logs"
TEXT_LOG = SAMPLE_LOGS / "INC-10025" / "payment-gateway.log"
JSONL_LOG = SAMPLE_LOGS / "INC-10025" / "pos-terminals.jsonl"
MAX_BYTES = 200_000  # small limit for the tests; the sample logs are ~105 KB at most


@pytest.fixture
def upload_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


@pytest.fixture
def api(client: TestClient, db_session: Session, upload_dir: Path) -> TestClient:
    """The API client, storing uploads in a temporary folder with a 200 KB limit."""
    app = client.app
    app.dependency_overrides[get_log_file_service] = lambda: LogFileService(  # type: ignore[attr-defined]
        db_session, upload_dir, MAX_BYTES
    )
    return client


def create_incident(api: TestClient, title: str = "POS transactions failing") -> int:
    response = api.post(
        "/api/incidents",
        json={"title": title, "priority": "P1", "affected_system": "Retail POS application"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def upload(api: TestClient, incident_id: int, name: str, content: bytes, field: str = "file"):
    return api.post(
        f"/api/incidents/{incident_id}/logs",
        files={field: (name, content, "application/octet-stream")},
    )


def stored_files(upload_dir: Path) -> list[Path]:
    return [p for p in upload_dir.rglob("*") if p.is_file()] if upload_dir.exists() else []


# --- Valid uploads ---------------------------------------------------------------


def test_upload_a_text_log(api, upload_dir):
    incident_id = create_incident(api)
    content = TEXT_LOG.read_bytes()

    response = upload(api, incident_id, "payment-gateway.log", content)

    assert response.status_code == 201
    body = response.json()
    assert body["incident_id"] == incident_id
    assert body["original_name"] == "payment-gateway.log"
    assert body["size_bytes"] == len(content)
    assert body["sha256"] == hashlib.sha256(content).hexdigest()
    assert body["content_type"] == "text/plain"  # decided by us, not the browser
    assert body["status"] == "parsed"  # parsed right after the upload (OPS-19)
    assert body["format"] == "text"
    assert body["entry_count"] > 0
    assert body["parse_error"] is None
    assert "storage_path" not in body  # internal

    [stored] = stored_files(upload_dir)
    assert stored.read_bytes() == content
    assert stored.parent == upload_dir / str(incident_id)
    assert stored.name != "payment-gateway.log"  # a generated name


def test_list_and_download(api):
    incident_id = create_incident(api)
    upload(api, incident_id, "payment-gateway.log", TEXT_LOG.read_bytes())
    jsonl = upload(api, incident_id, "pos-terminals.jsonl", JSONL_LOG.read_bytes()).json()
    assert jsonl["content_type"] == "application/x-ndjson"

    listed = api.get(f"/api/incidents/{incident_id}/logs").json()
    assert [f["original_name"] for f in listed] == ["payment-gateway.log", "pos-terminals.jsonl"]

    download = api.get(f"/api/incidents/{incident_id}/logs/{jsonl['id']}/download")
    assert download.status_code == 200
    assert download.content == JSONL_LOG.read_bytes()
    assert download.headers["content-disposition"].startswith("attachment;")
    assert 'filename="pos-terminals.jsonl"' in download.headers["content-disposition"]
    assert download.headers["x-content-type-options"] == "nosniff"


def test_upload_is_recorded_in_the_audit_log(api, db_session):
    incident_id = create_incident(api)
    log_id = upload(api, incident_id, "app.txt", b"2026-11-28 10:02:00 ERROR boom\n").json()["id"]

    event, parsed = AuditService(db_session).history("log_file", log_id)
    assert event.action == "log_file.uploaded"
    assert parsed.action == "log_file.parsed"  # OPS-19
    assert event.after is not None
    assert event.after["original_name"] == "app.txt"
    assert event.after["incident_id"] == incident_id
    assert "boom" not in str(event.after)  # never the file's content


def test_same_file_on_another_incident_is_fine(api):
    content = b"line one\nline two\n"
    first, second = create_incident(api, "First incident"), create_incident(api, "Second one")
    assert upload(api, first, "a.log", content).status_code == 201
    assert upload(api, second, "a.log", content).status_code == 201


# --- Rejected uploads --------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content", "status", "message"),
    [
        ("tool.exe", b"MZ fake program", 415, "not '.exe'"),
        ("archive.log.gz", b"compressed", 415, "not '.gz'"),
        ("README", b"text without extension", 415, "without an extension"),
        ("empty.log", b"", 422, "The file is empty."),
        ("binary.log", b"abc\x00def\n", 422, "NUL bytes"),
        ("latin1.log", "café\n".encode("latin-1"), 422, "isn't valid UTF-8"),
        ("cut.log", "ok €".encode()[:-1], 422, "middle of a character"),
    ],
)
def test_rejected_uploads(api, upload_dir, name, content, status, message):
    incident_id = create_incident(api)

    response = upload(api, incident_id, name, content)

    assert response.status_code == status
    assert message in response.json()["detail"]
    assert stored_files(upload_dir) == []  # nothing (not even a temp file) stays behind
    assert api.get(f"/api/incidents/{incident_id}/logs").json() == []


def test_too_large_file_is_rejected(api, upload_dir):
    incident_id = create_incident(api)

    response = upload(api, incident_id, "big.log", b"x" * (MAX_BYTES + 1))

    assert response.status_code == 413
    assert response.json()["detail"] == "The file is larger than the 0.190735 MB limit."
    assert stored_files(upload_dir) == []


def test_huge_request_is_refused_before_reading_it(api):
    """Content-Length far above the limit: refused without parsing the form."""
    incident_id = create_incident(api)
    response = api.post(
        f"/api/incidents/{incident_id}/logs",
        content=b"x" * (MAX_BYTES + 100_000),
        headers={"Content-Type": "multipart/form-data; boundary=whatever"},
    )
    assert response.status_code == 413


def test_exactly_the_limit_is_allowed(api):
    incident_id = create_incident(api)
    assert upload(api, incident_id, "edge.log", b"x" * MAX_BYTES).status_code == 201


def test_duplicate_upload_names_the_existing_file(api, upload_dir):
    incident_id = create_incident(api)
    first = upload(api, incident_id, "first-name.log", b"same content\n").json()

    response = upload(api, incident_id, "second-name.log", b"same content\n")

    assert response.status_code == 409
    assert f"'first-name.log' (log file {first['id']})" in response.json()["detail"]
    assert len(stored_files(upload_dir)) == 1


def test_missing_file_field(api):
    incident_id = create_incident(api)
    response = upload(api, incident_id, "a.log", b"text\n", field="document")
    assert response.status_code == 422
    assert "field named 'file'" in response.json()["detail"]


def test_unknown_incident(api, upload_dir):
    assert upload(api, 999_999, "a.log", b"text\n").status_code == 404
    assert api.get("/api/incidents/999999/logs").status_code == 404
    assert stored_files(upload_dir) == []


def test_download_unknown_or_other_incidents_file(api):
    first, second = create_incident(api, "First incident"), create_incident(api, "Second one")
    log_id = upload(api, first, "a.log", b"text\n").json()["id"]

    assert api.get(f"/api/incidents/{first}/logs/{log_id + 1000}/download").status_code == 404
    # The file exists, but belongs to another incident.
    response = api.get(f"/api/incidents/{second}/logs/{log_id}/download")
    assert response.status_code == 404


# --- Unsafe file names ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("../../etc/passwd.log", "passwd.log"),
        ("..\\..\\Windows\\evil.log", "evil.log"),
        ("/var/log/syslog.txt", "syslog.txt"),
        ('bad"name<>|.log', "bad_name___.log"),
        ("tab\tand\nnewline.log", "tabandnewline.log"),
        ("  spaced.log  ", "spaced.log"),
        (None, ""),
    ],
)
def test_safe_display_name(sent, kept):
    assert safe_display_name(sent) == kept


def test_long_names_keep_their_extension():
    name = safe_display_name("x" * 400 + ".jsonl")
    assert len(name) == 255
    assert name.endswith(".jsonl")


def test_path_traversal_name_stays_inside_the_upload_folder(api, upload_dir, tmp_path):
    incident_id = create_incident(api)

    response = upload(api, incident_id, "../../../escaped.log", b"text\n")

    assert response.status_code == 201
    assert response.json()["original_name"] == "escaped.log"
    [stored] = stored_files(upload_dir)
    assert stored.resolve().is_relative_to(upload_dir.resolve())
    assert not list(tmp_path.parent.glob("escaped.log"))
