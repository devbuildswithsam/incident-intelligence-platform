"""Log file uploads: checks, safe storage and the audit trail.

An upload is checked in this order, each problem with its own clear error:

1. the incident exists                          -> 404
2. the extension is .log, .txt, .json or .jsonl -> 415
3. the size is within the limit                 -> 413 (counted while copying)
4. the file isn't empty                         -> 422
5. the content is UTF-8 text without NUL bytes  -> 422
6. the same content isn't already uploaded      -> 409

Once stored, a background job ("parse_log_file", OPS-27) parses it into log
entries (LogParsingService). Until then the file is "uploaded". A file that
can't be parsed is still kept: it's marked "failed", not rejected.

Uploaded files are untrusted data. They're stored under a name we generate
(`<incident id>/<random>.log`), never under the name the user sent, so a name
like `../../etc/passwd.log` can't choose where a file is written.
"""

import codecs
import hashlib
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, RequestRejected
from app.jobs.types.parse_log_file import NAME as PARSE_JOB
from app.models.log_file import LogFile, LogFileStatus
from app.repositories.incident_repository import IncidentRepository
from app.repositories.log_file_repository import LogFileRepository
from app.services.audit_service import AuditService, snapshot
from app.services.job_service import JobService

ENTITY = "log_file"

# Allowed extensions and the content type we store and serve for each.
ALLOWED_TYPES = {
    ".log": "text/plain",
    ".txt": "text/plain",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
}
CHUNK_SIZE = 64 * 1024  # copy 64 KB at a time, never the whole file in memory
MAX_NAME_LENGTH = 255
# Characters that break download headers or Windows file names.
UNSAFE_NAME_CHARACTERS = frozenset('"<>|:*?')

NOT_TEXT = "This doesn't look like a text log file ({reason}). Upload UTF-8 text."


def safe_display_name(filename: str | None) -> str:
    """The user's file name, cleaned up for showing and downloading.

    Keeps only the last part of a path (either kind of slash), drops control
    characters, replaces characters that break headers or Windows file names,
    and limits the length. Even cleaned, it's never used as a path.
    """
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(
        "_" if char in UNSAFE_NAME_CHARACTERS else char for char in name if char.isprintable()
    ).strip()
    if len(name) > MAX_NAME_LENGTH:
        suffix = PurePosixPath(name).suffix[:20]
        name = name[: MAX_NAME_LENGTH - len(suffix)] + suffix
    return name


def _megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):g} MB"


class LogFileService:
    def __init__(
        self,
        session: Session,
        upload_dir: Path,
        max_bytes: int,
        audit: AuditService | None = None,
    ) -> None:
        self.session = session
        self.upload_dir = upload_dir
        self.max_bytes = max_bytes
        self.incidents = IncidentRepository(session)
        self.files = LogFileRepository(session)
        self.audit = audit or AuditService(session)

    def too_large(self) -> RequestRejected:
        limit = _megabytes(self.max_bytes)
        return RequestRejected(413, f"The file is larger than the {limit} limit.")

    # --- Reading -----------------------------------------------------------------

    def list_for_incident(self, incident_id: int) -> list[LogFile]:
        self._require_incident(incident_id)
        return self.files.list_for_incident(incident_id)

    def get(self, incident_id: int, log_file_id: int) -> LogFile:
        log_file = self.files.get(log_file_id)
        # Another incident's file is "not found" here.
        if log_file is None or log_file.incident_id != incident_id:
            raise NotFoundError("Log file", log_file_id)
        return log_file

    def path_of(self, log_file: LogFile) -> Path:
        """Where the file is on disk (checked to be inside the upload folder)."""
        root = self.upload_dir.resolve()
        path = (root / log_file.storage_path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise NotFoundError("Content of log file", log_file.id)
        return path

    # --- Uploading ---------------------------------------------------------------

    def upload(self, incident_id: int, filename: str | None, source: BinaryIO) -> LogFile:
        self._require_incident(incident_id)

        name = safe_display_name(filename)
        extension = PurePosixPath(name).suffix.lower()
        if extension not in ALLOWED_TYPES:
            allowed = ", ".join(ALLOWED_TYPES)
            got = f"'{extension}'" if extension else "a file without an extension"
            raise RequestRejected(415, f"Only {allowed} files are allowed, not {got}.")

        temp, size, sha256 = self._copy_and_check(source, self.upload_dir / str(incident_id))
        stored = temp  # the file to delete if anything below fails
        try:
            existing = self.files.find_by_hash(incident_id, sha256)
            if existing is not None:
                raise RequestRejected(
                    409,
                    "This file was already uploaded to this incident as "
                    f"'{existing.original_name}' (log file {existing.id}).",
                )
            storage_path = f"{incident_id}/{uuid4().hex}{extension}"
            stored = temp.replace(self.upload_dir / storage_path)

            log_file = self.files.add(
                LogFile(
                    incident_id=incident_id,
                    original_name=name,
                    storage_path=storage_path,
                    size_bytes=size,
                    sha256=sha256,
                    content_type=ALLOWED_TYPES[extension],
                    status=LogFileStatus.UPLOADED,
                )
            )
            self.session.flush()  # assigns the id
            self.audit.record(
                action="log_file.uploaded",
                entity_type=ENTITY,
                entity_id=log_file.id,
                after=snapshot(log_file),
            )
            self.session.commit()
        except IntegrityError as error:
            # The same file uploaded twice at the same moment: the database's
            # unique rule catches what the check above couldn't see yet.
            self.session.rollback()
            stored.unlink(missing_ok=True)
            duplicate = "This file was already uploaded to this incident."
            raise RequestRejected(409, duplicate) from error
        except BaseException:
            stored.unlink(missing_ok=True)
            raise

        # The upload is saved. Parsing runs as a background job (OPS-27): the
        # file stays "uploaded" until the worker has parsed it (or "failed").
        # It never deletes the stored file.
        JobService(self.session, self.audit).enqueue(
            PARSE_JOB,
            {"log_file_id": log_file.id, "upload_dir": str(self.upload_dir.resolve())},
            incident_id=incident_id,
        )
        self.session.refresh(log_file)  # parsed already if JOB_EXECUTION=inline
        return log_file

    # --- Internals ---------------------------------------------------------------

    def _require_incident(self, incident_id: int) -> None:
        if self.incidents.get(incident_id) is None:
            raise NotFoundError("Incident", incident_id)

    def _copy_and_check(self, source: BinaryIO, folder: Path) -> tuple[Path, int, str]:
        """Copy the upload to a temporary file, checking it on the way.

        Returns (temporary path, size in bytes, SHA-256). On any problem the
        temporary file is deleted and RequestRejected is raised.
        """
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / f".upload-{uuid4().hex}.tmp"
        digest = hashlib.sha256()
        # Decodes UTF-8 piece by piece, so a character split across two
        # chunks is still recognised.
        decoder = codecs.getincrementaldecoder("utf-8")()
        size = 0
        try:
            with temp.open("wb") as target:
                while chunk := source.read(CHUNK_SIZE):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise self.too_large()
                    if b"\x00" in chunk:
                        raise RequestRejected(422, NOT_TEXT.format(reason="it contains NUL bytes"))
                    try:
                        decoder.decode(chunk)
                    except UnicodeDecodeError as error:
                        reason = "it isn't valid UTF-8"
                        raise RequestRejected(422, NOT_TEXT.format(reason=reason)) from error
                    digest.update(chunk)
                    target.write(chunk)
            try:
                decoder.decode(b"", final=True)
            except UnicodeDecodeError as error:
                reason = "it ends in the middle of a character"
                raise RequestRejected(422, NOT_TEXT.format(reason=reason)) from error
            if size == 0:
                raise RequestRejected(422, "The file is empty.")
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        return temp, size, digest.hexdigest()
