"""Queries for the knowledge index: chunks in Postgres, their vectors in Qdrant.

ADR 0011 (chunks, configurations) and ADR 0020 (Qdrant, IIAPP-3). Postgres holds
each chunk's redacted text and metadata; `VectorRepository` holds its vectors.
The rules that keep the two in step live here, in one place:

- vectors are written **before** a chunk is marked embedded (`embedded_at`);
- deleting chunks deletes their points too; deleting a configuration's chunks
  drops its collection;
- a search reads IDs from Qdrant and the chunks from Postgres, so a point
  without a chunk is never shown.

No business rules, no commits.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai.embeddings.sparse import SparseVector
from app.models.knowledge import (
    EmbeddingConfig,
    EmbeddingConfigStatus,
    KnowledgeChunk,
    KnowledgeSourceType,
)
from app.repositories.vector_repository import SearchQuery, VectorPoint, VectorRepository


class KnowledgeRepository:
    def __init__(self, session: Session, vectors: VectorRepository | None = None) -> None:
        self.session = session
        self.vectors = vectors or VectorRepository()

    # --- Embedding configurations ----------------------------------------------------

    def config_by_fingerprint(self, fingerprint: str) -> EmbeddingConfig | None:
        query = select(EmbeddingConfig).where(EmbeddingConfig.fingerprint == fingerprint)
        return self.session.scalars(query).first()

    def active_config(self) -> EmbeddingConfig | None:
        query = select(EmbeddingConfig).where(
            EmbeddingConfig.status == EmbeddingConfigStatus.ACTIVE
        )
        return self.session.scalars(query).first()

    def configs(self) -> list[EmbeddingConfig]:
        """Every configuration ever registered, oldest first."""
        return list(self.session.scalars(select(EmbeddingConfig).order_by(EmbeddingConfig.id)))

    def configs_with_status(self, status: EmbeddingConfigStatus) -> list[EmbeddingConfig]:
        query = select(EmbeddingConfig).where(EmbeddingConfig.status == status)
        return list(self.session.scalars(query.order_by(EmbeddingConfig.id)))

    def lock_configs(self, config_ids: Sequence[int]) -> list[EmbeddingConfig]:
        """Lock these configuration rows until the transaction ends (SELECT ... FOR
        UPDATE) and reload them: two switches can't run at the same time (OPS-43)."""
        query = (
            select(EmbeddingConfig)
            .where(EmbeddingConfig.id.in_(config_ids))
            .order_by(EmbeddingConfig.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return list(self.session.scalars(query))

    def add_config(self, config: EmbeddingConfig) -> EmbeddingConfig:
        self.session.add(config)
        self.session.flush()  # assigns the id (the collection name needs it)
        return config

    def config(self, config_id: int) -> EmbeddingConfig | None:
        return self.session.get(EmbeddingConfig, config_id)

    # --- Vector collections (Qdrant) ---------------------------------------------------

    def create_collection(self, config: EmbeddingConfig, *, fresh: bool = False) -> str:
        """The configuration's Qdrant collection, created if missing (`fresh`: anew)."""
        return self.vectors.ensure_collection(config, fresh=fresh)

    def collection_exists(self, config: EmbeddingConfig) -> bool:
        return self.vectors.collection_exists(config)

    def drop_collection(self, config: EmbeddingConfig) -> bool:
        """Drop the configuration's collection (cleanup after a switch, OPS-43)."""
        return self.vectors.drop_collection(config)

    # --- Chunks ----------------------------------------------------------------------

    def delete_config_chunks(self, config_id: int) -> int:
        """Delete every chunk of one configuration, and its collection. Returns how many."""
        result = self.session.execute(
            delete(KnowledgeChunk).where(KnowledgeChunk.embedding_config_id == config_id)
        )
        config = self.config(config_id)
        if config is not None:
            self.vectors.drop_collection(config)
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    def config_chunk_counts(self) -> dict[int, tuple[int, int]]:
        """{config id: (chunks, chunks with a vector)} for every configuration with rows."""
        query = select(
            KnowledgeChunk.embedding_config_id, func.count(), func.count(KnowledgeChunk.embedded_at)
        ).group_by(KnowledgeChunk.embedding_config_id)
        return {
            int(cid): (int(total), int(done)) for cid, total, done in self.session.execute(query)
        }

    def indexed_sources(self, config_id: int, source_type: KnowledgeSourceType) -> dict[int, bool]:
        """{source id: complete?} for every source with rows in this configuration.
        Complete means every one of its chunks has a vector."""
        query = (
            select(
                KnowledgeChunk.source_id,
                func.count() == func.count(KnowledgeChunk.embedded_at),
            )
            .where(
                KnowledgeChunk.embedding_config_id == config_id,
                KnowledgeChunk.source_type == source_type,
            )
            .group_by(KnowledgeChunk.source_id)
        )
        return {int(source_id): bool(done) for source_id, done in self.session.execute(query)}

    def delete_chunks(
        self, config_id: int, source_type: KnowledgeSourceType, source_id: int
    ) -> None:
        """Delete one source's chunks in one configuration, and their points."""
        self.session.execute(
            delete(KnowledgeChunk).where(
                KnowledgeChunk.embedding_config_id == config_id,
                KnowledgeChunk.source_type == source_type,
                KnowledgeChunk.source_id == source_id,
            )
        )
        config = self.config(config_id)
        if config is not None:
            self.vectors.delete_source(config, source_type, source_id)

    def delete_source(self, source_type: KnowledgeSourceType, source_id: int) -> int:
        """Delete one source's chunks and points in **every** configuration (the source
        itself is being deleted). Returns how many chunks."""
        count = 0
        for config in self.configs():
            count += self.chunk_counts(config.id, source_type, source_id)[0]
            self.delete_chunks(config.id, source_type, source_id)
        return count

    def add_chunks(self, chunks: list[KnowledgeChunk]) -> None:
        self.session.add_all(chunks)

    def store_vectors(
        self,
        config: EmbeddingConfig,
        rows: Sequence[KnowledgeChunk],
        dense: Sequence[list[float]],
        sparse: Sequence[SparseVector],
        payload: dict[str, Any],
    ) -> None:
        """Write the rows' vectors to Qdrant, then mark the rows embedded. The rows
        must be flushed (they need their IDs). `payload` is the source's metadata.
        The collection is created if missing (a new or wiped Qdrant)."""
        self.vectors.upsert(
            config,
            [
                VectorPoint(
                    chunk_id=row.id,
                    dense=vector,
                    sparse=words,
                    payload={
                        "source_type": KnowledgeSourceType(row.source_type).value,
                        "source_id": row.source_id,
                        "chunk_index": row.chunk_index,
                        **payload,
                    },
                )
                for row, vector, words in zip(rows, dense, sparse, strict=True)
            ],
        )
        now = datetime.now(UTC)
        for row in rows:
            row.embedded_at = now

    def chunks(
        self,
        config_id: int,
        source_type: KnowledgeSourceType,
        source_id: int,
        only_unembedded: bool = False,
    ) -> list[KnowledgeChunk]:
        """One source's chunks for one configuration, in order."""
        query = (
            select(KnowledgeChunk)
            .where(
                KnowledgeChunk.embedding_config_id == config_id,
                KnowledgeChunk.source_type == source_type,
                KnowledgeChunk.source_id == source_id,
            )
            .order_by(KnowledgeChunk.chunk_index)
        )
        if only_unembedded:
            query = query.where(KnowledgeChunk.embedded_at.is_(None))
        return list(self.session.scalars(query))

    def chunk_counts(
        self, config_id: int, source_type: KnowledgeSourceType, source_id: int
    ) -> tuple[int, int]:
        """(chunks, chunks with an embedding) for one source and configuration."""
        query = select(func.count(), func.count(KnowledgeChunk.embedded_at)).where(
            KnowledgeChunk.embedding_config_id == config_id,
            KnowledgeChunk.source_type == source_type,
            KnowledgeChunk.source_id == source_id,
        )
        total, embedded = self.session.execute(query).one()
        return int(total), int(embedded)

    def chunk_counts_by_source(
        self, config_id: int, source_type: KnowledgeSourceType, source_ids: Sequence[int]
    ) -> dict[int, tuple[int, int]]:
        """(chunks, chunks with an embedding) per source, in one query. Sources without
        chunks are left out."""
        if not source_ids:
            return {}
        query = (
            select(KnowledgeChunk.source_id, func.count(), func.count(KnowledgeChunk.embedded_at))
            .where(
                KnowledgeChunk.embedding_config_id == config_id,
                KnowledgeChunk.source_type == source_type,
                KnowledgeChunk.source_id.in_(list(source_ids)),
            )
            .group_by(KnowledgeChunk.source_id)
        )
        return {
            int(source_id): (int(total), int(embedded))
            for source_id, total, embedded in self.session.execute(query)
        }

    def embedded_chunk_ids(self, config_id: int) -> set[int]:
        """IDs of every chunk marked embedded in this configuration (reindex checks)."""
        query = select(KnowledgeChunk.id).where(
            KnowledgeChunk.embedding_config_id == config_id,
            KnowledgeChunk.embedded_at.is_not(None),
        )
        return set(self.session.scalars(query))

    def mark_unembedded(self, chunk_ids: Sequence[int]) -> None:
        """Forget that these chunks were embedded (their points are missing)."""
        for chunk in self.session.scalars(
            select(KnowledgeChunk).where(KnowledgeChunk.id.in_(list(chunk_ids)))
        ):
            chunk.embedded_at = None

    # --- Search (OPS-40, IIAPP-3, IIAPP-4) -----------------------------------------------

    def search(
        self,
        config: EmbeddingConfig,
        queries: Sequence[SearchQuery],
        top_k: int,
        source_types: Sequence[KnowledgeSourceType] = (KnowledgeSourceType.DOCUMENT,),
        *,
        hybrid: bool = False,
        candidates: int = 20,
        categories: Sequence[str] | None = None,
    ) -> list[tuple[KnowledgeChunk, float]]:
        """The `top_k` best chunks of one configuration for the queries (in Qdrant: see
        VectorRepository.search), best first, each with its cosine similarity to
        the first query (1 = same direction). Points without a chunk in Postgres
        are left out."""
        found = self.vectors.search(
            config,
            queries,
            top_k,
            source_types,
            hybrid=hybrid,
            candidates=candidates,
            categories=categories,
        )
        if not found:
            return []
        chunks = self.session.scalars(
            select(KnowledgeChunk).where(KnowledgeChunk.id.in_([i for i, _ in found]))
        ).all()
        by_id = {chunk.id: chunk for chunk in chunks}
        return [(by_id[i], score) for i, score in found if i in by_id]

    def stored_vector(self, config: EmbeddingConfig, chunk: KnowledgeChunk) -> list[float] | None:
        """A chunk's own dense vector (to find its neighbours), or None."""
        if chunk.embedded_at is None:
            return None
        return self.vectors.dense_vector(config, chunk.id)
