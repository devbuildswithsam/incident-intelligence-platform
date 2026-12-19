"""Knowledge base documents: upload checks, safe storage, reading, audit (OPS-38).

An upload is checked in this order, each problem with its own clear error:

1. the extension is .pdf, .txt, .md or .markdown       -> 415
2. the category is one we know, the title fits         -> 422
3. the size is within DOCUMENT_UPLOAD_MAX_BYTES       -> 413 (counted while copying)
4. the file isn't empty                                -> 422
5. a PDF starts like a PDF; a text file is UTF-8 text  -> 422
6. the same file (same SHA-256) isn't already stored   -> 409, naming the existing document

Duplicates: the knowledge base holds each file once, whatever its title or
category, so search never returns the same passage twice. The 409 names the
existing document; a failed one can be retried through its job.

Once stored, a background job ("ingest_document", ADR 0009) extracts,
cleans and redacts the text, then chunks and embeds it for search (OPS-39;
see app/jobs/types/ingest_document.py). The
document stays "uploaded" until the worker picks it up.

Titles (OPS-59): a title the user types is kept. Without one, the file name
gives a first title ("sop-orion-queue.md" -> "sop orion queue"), and the
ingestion job replaces it with the document's own heading, taken from the
redacted text (app/preprocessing/titles.py), once it has read the file.

Uploaded files are untrusted data. They're stored under a name we generate
(`documents/<random>.pdf`), never under the name the user sent.

Deleting (IIAPP-3, admins only) removes the document everywhere: its chunks
in every embedding configuration, their vectors in Qdrant, its pages, its row
and its file. The audit log keeps what it was. Refused (409) while its
ingestion job is still queued or running.
"""

import codecs
import hashlib
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, RequestRejected
from app.core.permissions import Permission
from app.jobs.types.ingest_document import NAME as INGEST_JOB
from app.models.document import (
    Document,
    DocumentCategory,
    DocumentPage,
    DocumentStatus,
    DocumentType,
)
from app.models.job import Job, JobStatus
from app.models.knowledge import EmbeddingConfig, KnowledgeChunk, KnowledgeSourceType
from app.repositories.document_repository import DocumentRepository
from app.repositories.job_repository import JobRepository
from app.repositories.knowledge_repository import KnowledgeRepository
from app.services.audit_service import AuditService, snapshot
from app.services.authorization import authorize
from app.services.job_service import JobService
from app.services.knowledge_index_service import KnowledgeIndexService
from app.services.log_file_service import safe_display_name

ENTITY = "document"
STORAGE_FOLDER = "documents"  # inside settings.upload_dir

# Allowed extensions: the document type and the content type we store.
ALLOWED_TYPES: dict[str, tuple[DocumentType, str]] = {
    ".pdf": (DocumentType.PDF, "application/pdf"),
    ".txt": (DocumentType.TXT, "text/plain"),
    ".md": (DocumentType.MARKDOWN, "text/markdown"),
    ".markdown": (DocumentType.MARKDOWN, "text/markdown"),
}
CHUNK_SIZE = 64 * 1024  # copy 64 KB at a time, never the whole file in memory
MAX_TITLE_LENGTH = 200
PDF_MAGIC = b"%PDF-"  # every PDF file starts with this

NOT_TEXT = "This doesn't look like a UTF-8 text file ({reason})."


def _megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):g} MB"


def default_title(name: str) -> str:
    """ "sop-payment-gateway_db-pool.md" -> "sop payment gateway db pool"."""
    stem = PurePosixPath(name).stem.replace("_", " ").replace("-", " ")
    return " ".join(stem.split())[:MAX_TITLE_LENGTH] or "Untitled document"


class DocumentService:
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
        self.documents = DocumentRepository(session)
        self.audit = audit or AuditService(session)

    def too_large(self) -> RequestRejected:
        limit = _megabytes(self.max_bytes)
        return RequestRejected(413, f"The document is larger than the {limit} limit.")

    # --- Reading -----------------------------------------------------------------

    def list_documents(
        self,
        category: DocumentCategory | None = None,
        status: DocumentStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Document]:
        return self.documents.list_documents(category, status, limit, offset)

    def get(self, document_id: int) -> Document:
        document = self.documents.get(document_id)
        if document is None:
            raise NotFoundError("Document", document_id)
        return document

    def job_of(self, document: Document) -> Job | None:
        return JobRepository(self.session).get(document.job_id) if document.job_id else None

    def pages(self, document_id: int) -> list[DocumentPage]:
        """The redacted text, page by page (empty until ingestion has run)."""
        self.get(document_id)
        return self.documents.pages(document_id)

    def chunk_counts(self, document: Document) -> tuple[int, int]:
        """(chunks, embedded chunks) in the current embedding configuration."""
        return KnowledgeIndexService(self.session).document_counts(document.id)

    def list_chunk_counts(
        self, documents: list[Document]
    ) -> tuple[EmbeddingConfig | None, dict[int, tuple[int, int]]]:
        """For the list (OPS-44): the current configuration and each document's
        (chunks, embedded chunks) in it, in one query."""
        return KnowledgeIndexService(self.session).documents_counts([d.id for d in documents])

    def chunks(self, document_id: int) -> tuple[EmbeddingConfig | None, list[KnowledgeChunk]]:
        """The document's chunks (redacted text) and the configuration that made them."""
        self.get(document_id)
        return KnowledgeIndexService(self.session).document_chunks(document_id)

    def path_of(self, document: Document) -> Path:
        """Where the file is on disk (checked to be inside the upload folder)."""
        root = self.upload_dir.resolve()
        path = (root / document.storage_path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise NotFoundError("Content of document", document.id)
        return path

    # --- Uploading ---------------------------------------------------------------

    def upload(
        self,
        filename: str | None,
        source: BinaryIO,
        title: str | None = None,
        category: str | None = None,
    ) -> Document:
        name = safe_display_name(filename)
        extension = PurePosixPath(name).suffix.lower()
        if extension not in ALLOWED_TYPES:
            allowed = ", ".join(ALLOWED_TYPES)
            got = f"'{extension}'" if extension else "a file without an extension"
            raise RequestRejected(415, f"Only {allowed} files are allowed, not {got}.")
        file_type, content_type = ALLOWED_TYPES[extension]
        chosen_category = self._category(category)
        given_title = self._title(title)

        folder = self.upload_dir / STORAGE_FOLDER
        temp, size, sha256 = self._copy_and_check(source, folder, file_type)
        stored = temp  # the file to delete if anything below fails
        try:
            existing = self.documents.find_by_hash(sha256)
            if existing is not None:
                raise RequestRejected(
                    409,
                    f"This file is already in the knowledge base as '{existing.title}' "
                    f"(document {existing.id}, status {existing.status}).",
                )
            storage_path = f"{STORAGE_FOLDER}/{uuid4().hex}{extension}"
            stored = temp.replace(self.upload_dir / storage_path)

            document = self.documents.add(
                Document(
                    # No title typed: the file name for now; ingestion replaces
                    # it with the document's own heading (OPS-59).
                    title=given_title or default_title(name),
                    title_given=bool(given_title),
                    original_name=name,
                    storage_path=storage_path,
                    file_type=file_type,
                    category=chosen_category,
                    content_type=content_type,
                    size_bytes=size,
                    sha256=sha256,
                    status=DocumentStatus.UPLOADED,
                )
            )
            self.session.flush()  # assigns the id
            self.audit.record(
                action="document.uploaded",
                entity_type=ENTITY,
                entity_id=document.id,
                after=snapshot(document),
            )
            self.session.commit()
        except IntegrityError as error:
            # The same file uploaded twice at the same moment: the unique rule
            # on sha256 catches what the check above couldn't see yet.
            self.session.rollback()
            stored.unlink(missing_ok=True)
            raise RequestRejected(409, "This file is already in the knowledge base.") from error
        except BaseException:
            stored.unlink(missing_ok=True)
            raise

        self.start_ingestion(document)
        return document

    def start_ingestion(self, document: Document) -> Job:
        """Queue the ingestion job (or run it at once with JOB_EXECUTION=inline)."""
        job = JobService(self.session, self.audit).enqueue(
            INGEST_JOB,
            {"document_id": document.id, "upload_dir": str(self.upload_dir.resolve())},
        )
        document.job_id = job.id  # the job sets it too; this covers the "queued" case
        self.session.commit()
        self.session.refresh(document)  # ingested already if JOB_EXECUTION=inline
        return job

    # --- Deleting (IIAPP-3) ------------------------------------------------------

    def delete(self, document_id: int) -> int:
        """Delete the document, its chunks and vectors, pages and file. Commits.
        Returns how many chunks were deleted (all configurations)."""
        authorize(self.session, Permission.KNOWLEDGE_MANAGE, "delete a document")
        document = self.get(document_id)
        job = self.job_of(document)
        if job is not None and job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
            raise RequestRejected(
                409,
                f"Document {document.id} is still being ingested (job {job.id} is "
                f"{job.status}). Delete it once the job has finished.",
            )
        before = snapshot(document)
        path = self.upload_dir / document.storage_path
        # Chunks first, then their Qdrant points: if the commit below failed, a
        # chunk could be left without vectors, which `app.scripts.reindex` repairs.
        chunks = KnowledgeRepository(self.session).delete_source(
            KnowledgeSourceType.DOCUMENT, document.id
        )
        self.documents.delete(document)
        self.audit.record(
            action="document.deleted",
            entity_type=ENTITY,
            entity_id=document_id,
            before={**before, "chunks": chunks},
            note="Deleted with its chunks, vectors, pages and file.",
        )
        self.session.commit()
        root = self.upload_dir.resolve()
        if path.resolve().is_relative_to(root):
            path.unlink(missing_ok=True)
        return chunks

    # --- Internals ---------------------------------------------------------------

    @staticmethod
    def _category(value: str | None) -> DocumentCategory:
        if not value or not value.strip():
            return DocumentCategory.OTHER
        try:
            return DocumentCategory(value.strip().lower())
        except ValueError:
            allowed = ", ".join(category.value for category in DocumentCategory)
            raise RequestRejected(
                422, f"Unknown category '{value}'. Use one of: {allowed}."
            ) from None

    @staticmethod
    def _title(value: str | None) -> str:
        """The title the user typed, tidied ("" if none)."""
        title = " ".join((value or "").split())  # no line breaks or double spaces
        if len(title) > MAX_TITLE_LENGTH:
            raise RequestRejected(422, f"The title is longer than {MAX_TITLE_LENGTH} characters.")
        return title

    def _copy_and_check(
        self, source: BinaryIO, folder: Path, file_type: DocumentType
    ) -> tuple[Path, int, str]:
        """Copy the upload to a temporary file, checking it on the way.

        Returns (temporary path, size in bytes, SHA-256). On any problem the
        temporary file is deleted and RequestRejected is raised. Only the
        file's form is checked here; whether a PDF's text can be read is
        found out by the ingestion job.
        """
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / f".upload-{uuid4().hex}.tmp"
        digest = hashlib.sha256()
        is_text = file_type != DocumentType.PDF
        decoder = codecs.getincrementaldecoder("utf-8")()
        size = 0
        try:
            with temp.open("wb") as target:
                while chunk := source.read(CHUNK_SIZE):
                    if size == 0 and not is_text and not chunk.startswith(PDF_MAGIC):
                        raise RequestRejected(422, "This doesn't look like a PDF file.")
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise self.too_large()
                    if is_text:
                        self._check_text(chunk, decoder)
                    digest.update(chunk)
                    target.write(chunk)
            if size == 0:
                raise RequestRejected(422, "The file is empty.")
            if is_text:
                try:
                    decoder.decode(b"", final=True)
                except UnicodeDecodeError as error:
                    reason = "it ends in the middle of a character"
                    raise RequestRejected(422, NOT_TEXT.format(reason=reason)) from error
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        return temp, size, digest.hexdigest()

    @staticmethod
    def _check_text(chunk: bytes, decoder: codecs.IncrementalDecoder) -> None:
        if b"\x00" in chunk:
            raise RequestRejected(422, NOT_TEXT.format(reason="it contains NUL bytes"))
        try:
            decoder.decode(chunk)
        except UnicodeDecodeError as error:
            raise RequestRejected(422, NOT_TEXT.format(reason="it isn't valid UTF-8")) from error
