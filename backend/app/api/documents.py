"""Knowledge base document routes (OPS-38, OPS-39): upload, list, details, the
redacted text page by page, and its chunks for search.

All checks live in DocumentService. Like the log upload, the route reads the
multipart form itself, so it can refuse an oversized request from its
Content-Length header *before* reading the body.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.api.security import requires
from app.core.config import get_settings
from app.core.errors import RequestRejected
from app.core.permissions import Permission
from app.db.session import get_db
from app.models.document import Document, DocumentCategory, DocumentStatus
from app.schemas.document import (
    DocumentChunkRead,
    DocumentChunks,
    DocumentDetail,
    DocumentListItem,
    DocumentPageRead,
    DocumentRead,
    EmbeddingConfigRead,
    EmbeddingModelRead,
)
from app.schemas.job import JobRead
from app.services.document_service import DocumentService

router = APIRouter(prefix="/documents", tags=["documents"])

# Room for the multipart wrapping around the file (boundaries, part headers, fields).
MULTIPART_OVERHEAD = 64 * 1024


def get_document_service(db: Annotated[Session, Depends(get_db)]) -> DocumentService:
    settings = get_settings()
    return DocumentService(db, settings.upload_dir, settings.document_upload_max_bytes)


Service = Annotated[DocumentService, Depends(get_document_service)]
DocumentId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Document id")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Document not found"}}

# Describes the form in the API docs, so /docs shows a file picker.
UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "title": {"type": "string", "maxLength": 200},
                        "category": {
                            "type": "string",
                            "enum": [category.value for category in DocumentCategory],
                            "default": DocumentCategory.OTHER.value,
                        },
                    },
                }
            }
        },
    }
}
UPLOAD_ERRORS: dict[int | str, dict[str, str]] = {
    409: {"description": "The same file is already in the knowledge base"},
    413: {"description": "File larger than DOCUMENT_UPLOAD_MAX_BYTES"},
    415: {"description": "Extension is not .pdf, .txt, .md or .markdown"},
    422: {"description": "Empty, not a PDF / not UTF-8 text, bad category or title"},
}


def _form_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _detail(service: DocumentService, document: Document) -> DocumentDetail:
    job = service.job_of(document)
    chunk_count, embedded_count = service.chunk_counts(document)
    return DocumentDetail.model_validate(
        {
            **DocumentRead.model_validate(document).model_dump(),
            "job": JobRead.model_validate(job) if job else None,
            "chunk_count": chunk_count,
            "embedded_chunk_count": embedded_count,
        }
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=UPLOAD_BODY,
    responses=UPLOAD_ERRORS,
)
@requires(Permission.KNOWLEDGE_WRITE)
async def upload_document(request: Request, service: Service) -> DocumentDetail:
    """Upload one document (form field `file`, optional `title` and `category`).

    Answers at once; ingestion (extract → redact → chunk → embed → finish) runs in the
    background. Poll `GET /api/documents/{id}` to follow its steps.
    """
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > service.max_bytes + MULTIPART_OVERHEAD:
        raise service.too_large()

    async with request.form(max_files=1, max_fields=2) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise RequestRejected(422, "Send the document in a multipart form field named 'file'.")
        title, category = _form_text(form.get("title")), _form_text(form.get("category"))
        # The service is synchronous (database, disk), so it runs in a worker
        # thread instead of blocking the server's event loop.
        return await run_in_threadpool(
            lambda: _detail(service, service.upload(upload.filename, upload.file, title, category))
        )


@router.get("")
@requires(Permission.KNOWLEDGE_READ)
def list_documents(
    service: Service,
    category: DocumentCategory | None = None,
    status: DocumentStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> list[DocumentListItem]:
    """Knowledge base documents, newest upload first, with their ingestion status and
    their chunk counts and embedding model in the current embedding configuration."""
    documents = service.list_documents(category, status, limit, offset)
    config, counts = service.list_chunk_counts(documents)
    model = EmbeddingModelRead.model_validate(config, from_attributes=True) if config else None
    items = []
    for document in documents:
        chunks, embedded = counts.get(document.id, (0, 0))
        items.append(
            DocumentListItem.model_validate(
                {
                    **DocumentRead.model_validate(document).model_dump(),
                    "chunk_count": chunks,
                    "embedded_chunk_count": embedded,
                    "embedding_model": model if embedded else None,
                }
            )
        )
    return items


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={**NOT_FOUND, 409: {"description": "Its ingestion job is still running."}},
)
@requires(Permission.KNOWLEDGE_MANAGE)
def delete_document(document_id: DocumentId, service: Service) -> Response:
    """Delete a document from the knowledge base: its chunks and their vectors in
    Qdrant, its pages and its file. The audit log keeps what it was."""
    service.delete(document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{document_id}", responses=NOT_FOUND)
@requires(Permission.KNOWLEDGE_READ)
def get_document(document_id: DocumentId, service: Service) -> DocumentDetail:
    """A document and its ingestion job's step-by-step progress. Poll it while it runs."""
    return _detail(service, service.get(document_id))


@router.get("/{document_id}/pages", responses=NOT_FOUND)
@requires(Permission.KNOWLEDGE_READ)
def get_document_pages(document_id: DocumentId, service: Service) -> list[DocumentPageRead]:
    """The document's cleaned, **redacted** text, one item per page (PDF pages
    keep their numbers; a TXT or Markdown file is one page). Empty until ingested."""
    return [DocumentPageRead.model_validate(page) for page in service.pages(document_id)]


@router.get("/{document_id}/chunks", responses=NOT_FOUND)
@requires(Permission.KNOWLEDGE_READ)
def get_document_chunks(document_id: DocumentId, service: Service) -> DocumentChunks:
    """The document's chunks (redacted text) in the current embedding configuration,
    with the configuration's metadata: provider, model, model version, dimension and
    chunking version. Empty until ingestion has chunked it."""
    config, chunks = service.chunks(document_id)
    return DocumentChunks(
        document_id=document_id,
        embedding_config=EmbeddingConfigRead.model_validate(config) if config else None,
        chunks=[
            DocumentChunkRead.model_validate(
                {
                    "id": chunk.id,
                    "chunk_index": chunk.chunk_index,
                    "section": chunk.section,
                    "page": chunk.page,
                    "char_start": chunk.char_start,
                    "char_end": chunk.char_end,
                    "text": chunk.text,
                    "embedded": chunk.embedded_at is not None,
                    "created_at": chunk.created_at,
                    "embedded_at": chunk.embedded_at,
                }
            )
            for chunk in chunks
        ],
    )
