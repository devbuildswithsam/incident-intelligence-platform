"""The knowledge index: `embedding_configs` and `knowledge_chunks` (ADR 0011, OPS-39).

**embedding_configs**: one row per embedding configuration ever used. A
configuration is everything that changes the vectors: provider, model,
model version, dimension and chunking version. Its `fingerprint` (from
Settings.embedding_fingerprint) identifies it. Vectors made by different
configurations are never compared.

    building ──► active ──► retired        (at most one "active" row)

**knowledge_chunks**: one row per chunk **per configuration**. Documents
(OPS-39) and incidents (OPS-41: one "incident profile" chunk each, see
app/evidence/incident_profile.py) share the same table, told apart by
`source_type` + `source_id`. The `embedding` column is a pgvector
`vector` with no fixed dimension, so configurations with different models can
live side by side; each configuration gets its own partial HNSW index (see
KnowledgeRepository.create_vector_index).

A chunk's full metadata is its own columns plus its configuration's:
provider, model, model_version, dimension, chunking_version and created_at.
"""

from datetime import datetime
from enum import StrEnum

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class EmbeddingConfigStatus(StrEnum):
    BUILDING = "building"  # registered; its index is being (re)built (OPS-43)
    ACTIVE = "active"  # the one searches use
    RETIRED = "retired"  # replaced; its rows can be dropped


class KnowledgeSourceType(StrEnum):
    DOCUMENT = "document"  # documents.id (OPS-39)
    INCIDENT = "incident"  # incidents.id (OPS-41)
    # validated_resolutions.id. Reserved: OPS-41 puts the validated resolution
    # inside its incident's profile instead of indexing it on its own.
    RESOLUTION = "resolution"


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


class EmbeddingConfig(Base):
    __tablename__ = "embedding_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(16), unique=True)
    # Enough to rebuild the embedder later (the API key is never stored).
    provider: Mapped[str] = mapped_column(String(100))  # "mock" or the API host
    base_url: Mapped[str | None] = mapped_column(String(500))
    model: Mapped[str] = mapped_column(String(200))
    model_version: Mapped[str] = mapped_column(String(100), default="")
    dimension: Mapped[int] = mapped_column(Integer)
    chunking_version: Mapped[str] = mapped_column(String(100))  # "md-headings-v1:1200:200"
    status: Mapped[EmbeddingConfigStatus] = mapped_column(
        _enum(EmbeddingConfigStatus, "embedding_config_status"),
        default=EmbeddingConfigStatus.BUILDING,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"<EmbeddingConfig {self.id} {self.fingerprint} {self.model} {self.status}>"


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("embedding_config_id", "source_type", "source_id", "chunk_index"),
        Index("ix_knowledge_chunks_source", "source_type", "source_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # No separate index: the unique constraint above starts with this column.
    embedding_config_id: Mapped[int] = mapped_column(
        ForeignKey("embedding_configs.id", ondelete="CASCADE")
    )
    # No foreign key: the source can be a document, an incident or a resolution.
    source_type: Mapped[KnowledgeSourceType] = mapped_column(
        _enum(KnowledgeSourceType, "knowledge_source_type")
    )
    source_id: Mapped[int] = mapped_column(Integer)
    chunk_index: Mapped[int] = mapped_column(Integer)  # 0, 1, 2 ... inside the source
    # For citations: the heading path (Markdown) or the page number (PDF).
    section: Mapped[str | None] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer)
    # Where the chunk is in its page's redacted text (document_pages.text).
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)  # always redacted
    # SHA-256 of what was embedded (OPS-41, incidents only for now): an
    # unchanged incident is not sent to the embedding provider again.
    content_hash: Mapped[str | None] = mapped_column(String(64))
    # NULL between the "chunk" and the "embed" steps of ingestion.
    embedding: Mapped[list[float] | None] = mapped_column(Vector())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    embedding_config: Mapped[EmbeddingConfig] = relationship(lazy="joined")

    def __repr__(self) -> str:
        return (
            f"<KnowledgeChunk {self.id} {self.source_type}-{self.source_id}"
            f"#{self.chunk_index} cfg={self.embedding_config_id}>"
        )
