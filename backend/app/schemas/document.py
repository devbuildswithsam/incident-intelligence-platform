"""API shapes for knowledge base documents (OPS-38)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.document import DocumentCategory, DocumentStatus, DocumentType
from app.models.knowledge import EmbeddingConfigStatus
from app.schemas.job import JobRead


class DocumentRead(BaseModel):
    """A knowledge base document. Where it's stored on disk is internal, so not shown."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    original_name: str
    file_type: DocumentType
    category: DocumentCategory
    content_type: str
    size_bytes: int
    sha256: str
    status: DocumentStatus
    # Filled in by ingestion. Text files count as one page.
    page_count: int | None
    char_count: int | None
    # What redaction replaced, e.g. {"email": 2, "token": 1}.
    redaction_counts: dict[str, int] | None
    error: str | None
    # The ingestion job: poll GET /api/jobs/{job_id} (or the detail below).
    job_id: int | None
    uploaded_at: datetime
    processed_at: datetime | None


class DocumentDetail(DocumentRead):
    """A document plus its ingestion job, with each step's progress."""

    job: JobRead | None
    # In the current embedding configuration (OPS-39). Details: GET .../chunks.
    chunk_count: int = 0
    embedded_chunk_count: int = 0


class EmbeddingModelRead(BaseModel):
    """Which embedding model made a document's vectors (short form for the list)."""

    provider: str
    model: str
    model_version: str
    dimension: int


class DocumentListItem(DocumentRead):
    """A document in the list (OPS-44): its chunk counts in the current embedding
    configuration and that configuration's model, from one extra query for the page."""

    chunk_count: int = 0
    embedded_chunk_count: int = 0
    # None until at least one of its chunks is embedded with the current settings.
    embedding_model: EmbeddingModelRead | None = None


class DocumentPageRead(BaseModel):
    """One page of the document's cleaned, **redacted** text."""

    model_config = ConfigDict(from_attributes=True)

    page_number: int
    text: str


class EmbeddingConfigRead(BaseModel):
    """Everything that made a set of vectors (ADR 0011): shared by all its chunks."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    fingerprint: str
    provider: str  # "mock" or the API host, e.g. "localhost" for Ollama
    model: str
    model_version: str
    dimension: int
    chunking_version: str  # e.g. "md-headings-v1:1200:200"
    status: EmbeddingConfigStatus
    created_at: datetime
    activated_at: datetime | None


class DocumentChunkRead(BaseModel):
    """One chunk of the document's **redacted** text (OPS-39)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    chunk_index: int
    section: str | None  # heading path (Markdown)
    page: int | None  # page number (PDF)
    # Where it is in that page's redacted text (GET .../pages).
    char_start: int
    char_end: int
    text: str
    embedded: bool  # the vector itself is not returned (hundreds of numbers)
    created_at: datetime
    embedded_at: datetime | None


class DocumentChunks(BaseModel):
    """A document's chunks in the current embedding configuration, with its metadata."""

    document_id: int
    # None until the first document is chunked with the current settings.
    embedding_config: EmbeddingConfigRead | None
    chunks: list[DocumentChunkRead]
