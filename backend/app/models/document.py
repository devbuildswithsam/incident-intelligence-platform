"""The `documents` and `document_pages` tables: the knowledge base's files (OPS-38).

A document is an SOP, a past RCA report, a guide... uploaded as PDF, TXT or
Markdown. The file itself lives on disk (settings.upload_dir/documents/), under
a name we generate. Ingestion (a background job) extracts its text, cleans
it, redacts it and stores it in `document_pages`, one row per page:

    uploaded ──► processing ──► ready      (redacted text stored, ready to chunk)
                     │
                     └──► failed           (the content can't be read; see `error`)

`document_pages.text` is always **redacted**: the original text is never
stored in the database. The chunker (OPS-39) reads these rows.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class DocumentType(StrEnum):
    PDF = "pdf"
    TXT = "txt"
    MARKDOWN = "markdown"


class DocumentCategory(StrEnum):
    SOP = "sop"  # standard operating procedure / runbook
    RCA = "rca"  # a past root cause analysis report
    GUIDE = "guide"  # troubleshooting guide
    TECHNICAL = "technical"  # technical documentation
    OTHER = "other"


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"  # stored, ingestion not started
    PROCESSING = "processing"  # the ingestion job is running
    READY = "ready"  # redacted text stored
    FAILED = "failed"  # the content can't be read; the file is kept, see `error`


def _enum(enum_class: type[StrEnum], name: str) -> Enum:
    """VARCHAR + CHECK, like our other enums."""
    return Enum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    # True when the uploader typed the title. False: the title was made for
    # them, and ingestion replaces the file-name title with the document's own
    # heading (OPS-59). Rows from before OPS-59 count as given (never changed).
    title_given: Mapped[bool] = mapped_column(Boolean, server_default=true())
    original_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(255), unique=True)
    file_type: Mapped[DocumentType] = mapped_column(_enum(DocumentType, "document_type"))
    category: Mapped[DocumentCategory] = mapped_column(
        _enum(DocumentCategory, "document_category"), index=True
    )
    # Decided by us from the extension, not taken from the browser.
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # SHA-256 of the file: the same file can be in the knowledge base only once.
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[DocumentStatus] = mapped_column(
        _enum(DocumentStatus, "document_status"), default=DocumentStatus.UPLOADED, index=True
    )
    # Filled in by ingestion. Text files count as one page.
    page_count: Mapped[int | None] = mapped_column(Integer)
    char_count: Mapped[int | None] = mapped_column(Integer)  # of the redacted text
    # What redaction replaced, e.g. {"email": 2, "token": 1}. Counts only.
    redaction_counts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    # The latest ingestion job, for its step-by-step progress.
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    pages: Mapped[list["DocumentPage"]] = relationship(
        back_populates="document",
        order_by="DocumentPage.page_number",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<Document {self.id} {self.title!r} {self.status}>"


class DocumentPage(Base):
    """One page of a document's **redacted**, cleaned text."""

    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("document_id", "page_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # No separate index: the unique (document_id, page_number) constraint has one.
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page_number: Mapped[int] = mapped_column(Integer)  # 1, 2, 3 ...
    text: Mapped[str] = mapped_column(Text)

    document: Mapped[Document] = relationship(back_populates="pages")

    def __repr__(self) -> str:
        return f"<DocumentPage {self.document_id}.{self.page_number}>"
