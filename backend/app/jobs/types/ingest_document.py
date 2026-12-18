"""Job type "ingest_document": turn an uploaded document into redacted text (OPS-38).

Payload: {"document_id": 4, "upload_dir": "/data/uploads"}. Steps:

    extract   read the file's text page by page (pypdf for PDFs), clean it,
              drop repeated headers/footers; the document becomes "processing"
    redact    redact the text with one Redactor for the whole document (the
              same email is <EMAIL_1> on every page) and store it in
              document_pages, one row per page; if the uploader typed no
              title, take the document's own title from the redacted text
              (OPS-59, app/preprocessing/titles.py)
    chunk     cut the redacted pages into chunks (app/preprocessing/chunking.py)
              and store them in knowledge_chunks, for the current embedding
              configuration, without vectors yet
    embed     embed those chunks in batches with the configured embedding
              provider (each API call is recorded in llm_calls)
    finish    mark the document "ready" (and audit it)

**Unredacted text is never stored**, not even in the job's `result` (which
keeps only counts). So "redact" reads the file again instead of taking the
text from "extract": extraction is fast and gives the same text every time.

A document whose text can't be read (a scanned PDF, a password, a broken
file) is not a failed job: the job did its work, and the outcome ("failed",
with the reason) is on the document, like log parsing. The remaining steps
then say "Skipped". Unexpected errors (the database, a missing file) fail the
job, which can be retried (POST /api/jobs/{id}/retry).

Chunking and embedding (OPS-39, ADR 0011) only read `document_pages`, which
is already redacted, so only redacted text reaches the embedding provider.
During a rebuild (the settings point to a new embedding configuration,
OPS-43), "chunk" and "embed" write to **both** the new configuration and the
still active one, so the index that answers searches doesn't miss the new
document. If the old embedder fails, only the new index gets it (the job
still succeeds); the re-embedding job's final check covers that case.
"embed" saves each batch as it arrives: a retried job sends only the chunks
that still have no vector. A provider error (rate limit that didn't clear,
wrong dimension, unreachable Ollama) marks the document "failed" with the
reason and fails the job, so it can be retried once the provider is fixed.
Jobs created before the step list changed keep their old step rows; the
runner needs the step lists to match, so finish or drop those first.
"""

import logging
from datetime import UTC, datetime
from pathlib import Path

from app.ai.providers import LLMError
from app.core.config import get_settings
from app.jobs.registry import JobContext, JobStepDef, JobType, register
from app.models.document import Document, DocumentPage, DocumentStatus
from app.preprocessing.documents import ExtractedDocument, ExtractionError, extract_document
from app.preprocessing.redaction import Redactor
from app.preprocessing.titles import find_title
from app.repositories.document_repository import DocumentRepository
from app.services.audit_service import AuditService
from app.services.knowledge_index_service import DOCUMENT, KnowledgeIndexService

logger = logging.getLogger(__name__)

NAME = "ingest_document"
ENTITY = "document"
UNREADABLE = "unreadable"  # key in context.state when the content can't be read
SKIPPED = "Skipped: the document's text could not be read (see the document's error)."


def _document(context: JobContext) -> Document:
    document_id = int(context.payload["document_id"])
    document = DocumentRepository(context.session).get(document_id)
    if document is None:
        raise LookupError(f"Document {document_id} no longer exists.")
    return document


def _extract(context: JobContext, document: Document) -> ExtractedDocument:
    # Imported here: services import the job system (circular otherwise).
    from app.services.document_service import DocumentService

    settings = get_settings()
    upload_dir = Path(context.payload.get("upload_dir") or settings.upload_dir)
    path = DocumentService(context.session, upload_dir, max_bytes=0).path_of(document)
    return extract_document(path, document.file_type.value, settings.document_max_pages)


def _plural(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def extract(context: JobContext) -> str:
    document = _document(context)
    document.job_id = context.job.id
    document.status = DocumentStatus.PROCESSING
    document.error = None
    context.progress(f"Reading {document.original_name}…")  # commits: "processing" shows
    try:
        extracted = _extract(context, document)
    except ExtractionError as error:
        _mark_failed(context, document, str(error))
        context.state[UNREADABLE] = True
        return f"Could not read the document: {error}"

    context.state.pop(UNREADABLE, None)
    document.page_count = len(extracted.pages)
    context.state["pages"] = len(extracted.pages)
    context.state["extractor"] = extracted.extractor
    context.state["removed_lines"] = extracted.removed_lines
    removed = (
        f"; removed {_plural(extracted.removed_lines, 'header/footer line')}"
        if extracted.removed_lines
        else ""
    )
    return (
        f"Extracted {_plural(len(extracted.pages), 'page')}, "
        f"{_plural(extracted.char_count, 'character')} ({extracted.extractor}){removed}."
    )


def redact(context: JobContext) -> str:
    if context.state.get(UNREADABLE):
        return SKIPPED
    document = _document(context)
    extracted = _extract(context, document)  # again: see the module docstring

    redactor = Redactor.from_settings()  # one per document: consistent placeholders
    pages = [
        DocumentPage(page_number=page.number, text=redactor.redact(page.text).text)
        for page in extracted.pages
    ]
    DocumentRepository(context.session).replace_pages(document, pages)
    counts = dict(sorted(redactor.totals.items()))  # of the stored text only
    document.redaction_counts = counts
    document.char_count = sum(len(page.text) for page in pages)
    context.state["redaction_counts"] = counts
    titled = _own_title(context, document, extracted, pages, redactor)
    if not counts:
        return f"Nothing to redact; stored {_plural(len(pages), 'page')} of text.{titled}"
    found = ", ".join(f"{count} {kind}" for kind, count in counts.items())
    return (
        f"Redacted {_plural(sum(counts.values()), 'value')} ({found}); "
        f"stored {_plural(len(pages), 'page')} of redacted text.{titled}"
    )


def _own_title(
    context: JobContext,
    document: Document,
    extracted: ExtractedDocument,
    pages: list[DocumentPage],
    redactor: Redactor,
) -> str:
    """Give an untitled upload its own title (OPS-59). Returns a note for the step message.

    Only when the uploader typed no title. The title comes from the redacted
    first page, and the PDF metadata title is redacted with the same redactor
    (same placeholders), so the title can never hold a secret. Nothing found:
    the file-name title stays. Runs before "chunk", so everything after
    ingestion shows the new title.
    """
    if document.title_given:
        return ""
    # Imported here: services import the job system (circular otherwise).
    from app.services.document_service import MAX_TITLE_LENGTH, default_title

    metadata = extracted.metadata_title
    found = find_title(
        document.file_type.value,
        pages[0].text if pages else "",
        redactor.redact(metadata).text if metadata else None,
        MAX_TITLE_LENGTH,
    )
    title = found or default_title(document.original_name)
    if title == document.title:
        return ""
    previous, document.title = document.title, title
    AuditService(context.session).record(
        action="document.title_set",
        entity_type=ENTITY,
        entity_id=document.id,
        before={"title": previous},
        after={"title": title},
    )
    return f' Title taken from the document: "{title}".'


def chunk(context: JobContext) -> str:
    if context.state.get(UNREADABLE):
        return SKIPPED
    document = _document(context)
    pages = DocumentRepository(context.session).pages(document.id)
    config, rows = KnowledgeIndexService(context.session).chunk_document(document, pages)
    context.state["embedding_config_id"] = config.id
    context.state["chunks"] = len(rows)
    largest = max((len(row.text) for row in rows), default=0)
    return (
        f"Cut {_plural(len(pages), 'page')} into {_plural(len(rows), 'chunk')} "
        f"(rules {config.chunking_version}; largest {largest:,} characters)."
    )


def embed(context: JobContext) -> str:
    if context.state.get(UNREADABLE):
        return SKIPPED
    document = _document(context)
    service = KnowledgeIndexService(context.session)
    configs = service.index_configs()  # the current one first; during a rebuild the active too
    current = configs[0]
    pages: list[DocumentPage] | None = None
    lines: list[str] = []
    for config in configs:
        if service.repository.chunk_counts(config.id, DOCUMENT, document.id)[0] == 0:
            # The settings changed (or a rebuild started) since "chunk" ran:
            # chunk for this configuration now.
            if pages is None:
                pages = DocumentRepository(context.session).pages(document.id)
            service.chunk_document_for(document, pages, config)

        def progress(done: int, total: int, label: str = config.model) -> None:
            context.progress(f"Embedded {done:,} of {_plural(total, 'chunk')} ({label})…")

        try:
            outcome = service.embed_document(
                document, config, job_id=context.job.id, on_batch=progress
            )
        except (LLMError, ValueError) as error:
            if config.id != current.id:
                # The old, still active index during a rebuild (OPS-43): its
                # embedder may be gone. The new index has the document, and
                # the re-embedding job's final check adds it again if needed.
                logger.warning("Document %s not added to the old index: %s", document.id, error)
                lines.append(f"Not added to the old active index ({error}).")
                continue
            # Keep the reason on the document (committed, so the runner's rollback
            # of this step doesn't lose it), then fail the job: it can be retried.
            _mark_failed(context, document, f"Embedding failed: {error}")
            context.session.commit()
            raise
        if config.id == current.id:
            context.state["chunks"] = service.repository.chunk_counts(
                config.id, DOCUMENT, document.id
            )[0]
            context.state["embedded"] = outcome.embedded
            lines.insert(
                0,
                f"Embedded {_plural(outcome.embedded, 'chunk')} with {outcome.provider}/"
                f"{outcome.model} ({config.dimension} dimensions) in "
                f"{_plural(outcome.calls, 'call')}.",
            )
        else:
            lines.append(
                f"Also embedded {_plural(outcome.embedded, 'chunk')} into the active index "
                f"(configuration {config.id}) while the new one is being built."
            )
    context.state["embedding_config_id"] = current.id
    return " ".join(lines)


def finish(context: JobContext) -> str:
    if context.state.get(UNREADABLE):
        return SKIPPED
    document = _document(context)
    document.status = DocumentStatus.READY
    document.error = None
    document.processed_at = datetime.now(UTC)
    AuditService(context.session).record(
        action="document.ingested",
        entity_type=ENTITY,
        entity_id=document.id,
        before={"status": DocumentStatus.PROCESSING.value},
        after={
            "status": DocumentStatus.READY.value,
            "page_count": document.page_count,
            "char_count": document.char_count,
            "redaction_counts": document.redaction_counts,
            "chunks": context.state.get("chunks", 0),
            "embedding_config_id": context.state.get("embedding_config_id"),
        },
    )
    return (
        f"Ready: {_plural(document.page_count or 0, 'page')} of redacted text, "
        f"{_plural(context.state.get('chunks', 0), 'chunk')} searchable."
    )


def _mark_failed(context: JobContext, document: Document, reason: str) -> None:
    document.status = DocumentStatus.FAILED
    document.error = reason
    document.processed_at = datetime.now(UTC)
    AuditService(context.session).record(
        action="document.ingestion_failed",
        entity_type=ENTITY,
        entity_id=document.id,
        before={"status": DocumentStatus.PROCESSING.value},
        after={"status": DocumentStatus.FAILED.value, "error": reason},
    )


# The ingestion steps, in order.
STEPS: tuple[JobStepDef, ...] = (
    JobStepDef("extract", extract),
    JobStepDef("redact", redact),
    JobStepDef("chunk", chunk),
    JobStepDef("embed", embed),
    JobStepDef("finish", finish),
)

register(JobType(NAME, STEPS))
