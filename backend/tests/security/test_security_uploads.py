"""Security: hostile uploads (OPS-89).

Uploaded log files and documents are untrusted. These tests send what an
attacker (or an unlucky export) might: oversized files, other file types
renamed to an allowed extension, path tricks in names, NUL bytes, enormous
lines, and a "decompression bomb" PDF. Each must be refused, or handled
within bounded time and memory, without writing outside the upload folder.
"""

import io
import time
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import NameObject, StreamObject
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.documents import get_document_service
from app.models.log_entry import LogEntry
from app.services.document_service import DocumentService
from app.services.log_parsing_service import MAX_TEXT_LENGTHS
from tests.test_log_upload import (
    MAX_BYTES,
    api,  # noqa: F401  (fixture)
    create_incident,
    stored_files,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 64
ZIP = b"PK\x03\x04\x14\x00\x00\x00\x08\x00" + b"\x00" * 64
ELF = b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64
WINDOWS_EXE = b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 64


# --- log files ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("screenshot.log", PNG),
        ("archive.txt", ZIP),
        ("binary.log", ELF),
        ("setup.json", WINDOWS_EXE),
        ("latin1.log", "café crème".encode("latin-1")),
    ],
)
def test_other_file_types_renamed_to_a_log_are_refused(api, upload_dir, name, content):  # noqa: F811
    response = upload(api, create_incident(api), name, content)
    assert response.status_code == 422
    assert "text" in response.json()["detail"]
    assert stored_files(upload_dir) == []  # nothing kept


@pytest.mark.parametrize("name", ["payload.exe", "report.log.exe", "page.html", "x.svg", "noext"])
def test_extensions_outside_the_list_are_refused(api, upload_dir, name):  # noqa: F811
    response = upload(api, create_incident(api), name, b"2026-11-28 10:00:00 INFO ok\n")
    assert response.status_code == 415
    assert stored_files(upload_dir) == []


def test_oversized_logs_are_refused_without_keeping_anything(api, upload_dir):  # noqa: F811
    response = upload(api, create_incident(api), "big.log", b"x" * (MAX_BYTES + 1))
    assert response.status_code == 413
    assert stored_files(upload_dir) == []


@pytest.mark.parametrize(
    "name",
    [
        "../../../../etc/passwd.log",
        "..\\..\\..\\Windows\\win.ini.log",
        "/absolute/path/app.log",
        "C:\\Users\\Public\\app.log",
        "....//....//app.log",
        'quote"and<angle>.log',
        "line\r\nbreak.log",
    ],
)
def test_file_names_never_choose_where_a_file_is_written(api, upload_dir, tmp_path, name):  # noqa: F811
    response = upload(api, create_incident(api), name, b"2026-11-28 10:00:00 ERROR boom\n")
    assert response.status_code == 201, response.text
    files = stored_files(upload_dir)
    assert len(files) == 1
    assert files[0].resolve().is_relative_to(upload_dir.resolve())
    assert files[0].suffix == ".log" and files[0].name != Path(name).name  # our name, not theirs
    shown = response.json()["original_name"]
    assert "/" not in shown and "\\" not in shown and "\n" not in shown and '"' not in shown
    # The download header can't be split or broken by the name.
    download = api.get(
        f"/api/incidents/{response.json()['incident_id']}/logs/{response.json()['id']}/download"
    )
    assert download.status_code == 200
    assert "\n" not in download.headers["content-disposition"]
    assert download.headers["x-content-type-options"] == "nosniff"


def test_nul_bytes_are_refused(api, upload_dir):  # noqa: F811
    response = upload(api, create_incident(api), "nul.log", b"2026-11-28 ERROR a\x00b\n")
    assert response.status_code == 422
    assert "NUL" in response.json()["detail"]


@pytest.mark.parametrize("unit", ["a.", "a", "a-", "x=a ", "1.", "a@"])
def test_an_enormous_line_is_parsed_quickly_and_cut(api, db_session, unit):  # noqa: F811
    # One ~150 KB line of a pattern that used to make the redaction and
    # template regexes take minutes (quadratic backtracking, fixed in OPS-89).
    line = "2026-11-28 10:00:00 ERROR " + unit * (150_000 // len(unit))
    started = time.perf_counter()
    response = upload(api, create_incident(api), "long.log", line.encode() + b"\n")
    elapsed = time.perf_counter() - started

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "parsed"
    assert elapsed < 20, f"parsing took {elapsed:.1f}s"
    entry = db_session.scalars(select(LogEntry)).one()
    assert len(entry.message) <= MAX_TEXT_LENGTHS["message"] + 40
    assert "more characters]" in entry.message
    assert len(entry.raw) <= MAX_TEXT_LENGTHS["raw"] + 40


def test_a_huge_stack_trace_is_cut(api, db_session):  # noqa: F811
    lines = ["2026-11-28 10:00:00 ERROR NullPointerException"]
    lines += [f"    at com.example.Deep.frame{n}(Deep.java:{n})" for n in range(4000)]
    response = upload(api, create_incident(api), "trace.log", "\n".join(lines).encode())
    assert response.status_code == 201
    entry = db_session.scalars(select(LogEntry)).one()
    assert len(entry.stack_trace) <= MAX_TEXT_LENGTHS["stack_trace"] + 40
    assert entry.end_line_no == 4001  # every line is still accounted for


# --- documents ----------------------------------------------------------------------

DOC_LIMIT = 2_000_000


@pytest.fixture
def docs_api(client: TestClient, db_session: Session, upload_dir: Path) -> TestClient:  # noqa: F811
    client.app.dependency_overrides[get_document_service] = lambda: DocumentService(  # type: ignore[attr-defined]
        db_session, upload_dir, DOC_LIMIT
    )
    return client


def upload_document(client: TestClient, name: str, content: bytes):
    return client.post("/api/documents", files={"file": (name, content, "x/y")})


def pdf_bomb(uncompressed_mb: int = 100) -> bytes:
    """A one-page PDF whose page content inflates from ~100 KB to `uncompressed_mb` MB."""
    compressor = zlib.compressobj(9)
    chunk = b" " * (1024 * 1024)
    data = b"".join(compressor.compress(chunk) for _ in range(uncompressed_mb))
    data += compressor.flush()
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    stream = StreamObject()
    stream.set_data(b"")  # replaced by the raw compressed bytes below
    stream._data = data  # noqa: SLF001  (write the bomb as is, not re-encoded)
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    page[NameObject("/Contents")] = writer._add_object(stream)  # noqa: SLF001
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_a_decompression_bomb_pdf_fails_cleanly(docs_api):
    bomb = pdf_bomb()
    assert len(bomb) < DOC_LIMIT  # small on disk, 100 MB inflated
    started = time.perf_counter()
    response = upload_document(docs_api, "bomb.pdf", bomb)
    elapsed = time.perf_counter() - started

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "failed", body  # refused by pypdf's inflate limit
    assert body["error"]
    assert elapsed < 30, f"took {elapsed:.1f}s"


@pytest.mark.parametrize(
    ("name", "content"),
    [("fake.pdf", ZIP), ("image.pdf", PNG), ("program.pdf", WINDOWS_EXE)],
)
def test_other_files_renamed_to_pdf_fail_cleanly(docs_api, name, content):
    response = upload_document(docs_api, name, content)
    assert response.status_code in (201, 422), response.text
    if response.status_code == 201:
        assert response.json()["status"] == "failed"


@pytest.mark.parametrize("name", ["page.html", "image.svg", "script.js", "archive.zip", "doc.docx"])
def test_document_types_outside_the_list_are_refused(docs_api, upload_dir, name):  # noqa: F811
    response = upload_document(docs_api, name, b"<script>alert(1)</script>")
    assert response.status_code == 415
    assert stored_files(upload_dir) == []


def test_markup_in_a_markdown_document_stays_text(docs_api):
    hostile = (
        b"# Runbook\n\n<script>alert('x')</script>\n<img src=x onerror=alert(1)>\nRestart it.\n"
    )
    response = upload_document(docs_api, "runbook.md", hostile)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "ready"
    # Served as JSON (the UI renders it as text, never as HTML).
    chunks = docs_api.get(f"/api/documents/{body['id']}/chunks")
    assert chunks.headers["content-type"].startswith("application/json")
