"""Database queries for the knowledge index (ADR 0011). No business rules, no commits."""

from collections.abc import Sequence

from pgvector.sqlalchemy import Vector
from sqlalchemy import TextClause, bindparam, delete, func, select, text
from sqlalchemy.orm import Session

from app.models.knowledge import (
    EmbeddingConfig,
    EmbeddingConfigStatus,
    KnowledgeChunk,
    KnowledgeSourceType,
)

VECTOR_INDEX_PREFIX = "ix_knowledge_chunks_hnsw_cfg_"  # alembic/env.py ignores these
# pgvector's HNSW index returns at most `hnsw.ef_search` rows (default 40).
HNSW_DEFAULT_EF_SEARCH = 40


def vector_index_name(config: EmbeddingConfig) -> str:
    return f"{VECTOR_INDEX_PREFIX}{config.id}"


class KnowledgeRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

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
        self.session.flush()  # assigns the id (the index name needs it)
        return config

    def create_vector_index(self, config: EmbeddingConfig) -> str:
        """One HNSW index (cosine) for this configuration's rows only.

        The column has no fixed dimension, so the index is on the expression
        `embedding::vector(N)` and limited to this configuration's rows. A
        search must use the same expression and filter (ADR 0011, section 6).
        """
        name = vector_index_name(config)
        # Identifiers and the dimension can't be bind parameters. They're
        # integers from our own row, never user input.
        self.session.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS {name} ON knowledge_chunks "
                f"USING hnsw ((embedding::vector({int(config.dimension)})) vector_cosine_ops) "
                f"WHERE embedding_config_id = {int(config.id)}"
            )
        )
        return name

    def vector_index_exists(self, config: EmbeddingConfig) -> bool:
        query = text("SELECT 1 FROM pg_indexes WHERE indexname = :name")
        return bool(self.session.execute(query, {"name": vector_index_name(config)}).scalar())

    def drop_vector_index(self, config: EmbeddingConfig) -> str:
        """Drop this configuration's HNSW index (cleanup after a switch, OPS-43)."""
        name = vector_index_name(config)
        self.session.execute(text(f"DROP INDEX IF EXISTS {name}"))  # our own name, see above
        return name

    # --- Chunks ----------------------------------------------------------------------

    def delete_config_chunks(self, config_id: int) -> int:
        """Delete every chunk of one configuration. Returns how many."""
        result = self.session.execute(
            delete(KnowledgeChunk).where(KnowledgeChunk.embedding_config_id == config_id)
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    def config_chunk_counts(self) -> dict[int, tuple[int, int]]:
        """{config id: (chunks, chunks with a vector)} for every configuration with rows."""
        query = select(
            KnowledgeChunk.embedding_config_id, func.count(), func.count(KnowledgeChunk.embedding)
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
                func.count() == func.count(KnowledgeChunk.embedding),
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
        self.session.execute(
            delete(KnowledgeChunk).where(
                KnowledgeChunk.embedding_config_id == config_id,
                KnowledgeChunk.source_type == source_type,
                KnowledgeChunk.source_id == source_id,
            )
        )

    def add_chunks(self, chunks: list[KnowledgeChunk]) -> None:
        self.session.add_all(chunks)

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
            query = query.where(KnowledgeChunk.embedding.is_(None))
        return list(self.session.scalars(query))

    def chunk_counts(
        self, config_id: int, source_type: KnowledgeSourceType, source_id: int
    ) -> tuple[int, int]:
        """(chunks, chunks with an embedding) for one source and configuration."""
        query = select(func.count(), func.count(KnowledgeChunk.embedding)).where(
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
            select(KnowledgeChunk.source_id, func.count(), func.count(KnowledgeChunk.embedding))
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

    # --- Search (OPS-40) -------------------------------------------------------------

    def search_statement(
        self, config: EmbeddingConfig, source_types: Sequence[KnowledgeSourceType]
    ) -> TextClause:
        """The nearest-chunks query for one configuration (ADR 0011, section 6).

        It repeats the index's expression (`embedding::vector(N)`) and filter
        (`embedding_config_id = <id>`) exactly, so Postgres can use that
        configuration's HNSW index. The ID, the dimension and the source types
        are written into the SQL, not bound: a bound value could stop the
        planner from matching the partial index. They come from our own row
        and enum, never from user input. Parameters: `query` (the question's
        vector) and `top_k`.
        """
        dimension, config_id = int(config.dimension), int(config.id)
        types = ", ".join(f"'{KnowledgeSourceType(t).value}'" for t in source_types)
        return text(
            f"SELECT id, 1 - (embedding::vector({dimension}) <=> "
            f"CAST(:query AS vector({dimension}))) AS score "
            "FROM knowledge_chunks "
            f"WHERE embedding_config_id = {config_id} AND source_type IN ({types}) "
            f"ORDER BY embedding::vector({dimension}) <=> CAST(:query AS vector({dimension})) "
            "LIMIT :top_k"
        ).bindparams(bindparam("query", type_=Vector(dimension)))

    def search(
        self,
        config: EmbeddingConfig,
        vector: list[float],
        top_k: int,
        source_types: Sequence[KnowledgeSourceType] = (KnowledgeSourceType.DOCUMENT,),
    ) -> list[tuple[KnowledgeChunk, float]]:
        """The `top_k` chunks of one configuration closest to `vector` (cosine),
        best first, with their similarity score (1 = same direction)."""
        if top_k > HNSW_DEFAULT_EF_SEARCH:  # let the index return enough rows
            self.session.execute(
                text("SELECT set_config('hnsw.ef_search', :value, true)"), {"value": str(top_k)}
            )
        rows = self.session.execute(
            self.search_statement(config, source_types), {"query": vector, "top_k": top_k}
        ).all()
        scores = {row.id: float(row.score) for row in rows if row.score is not None}
        if not scores:
            return []
        chunks = self.session.scalars(
            select(KnowledgeChunk).where(KnowledgeChunk.id.in_(scores))
        ).all()
        by_id = {chunk.id: chunk for chunk in chunks}
        return [(by_id[i], score) for i, score in scores.items() if i in by_id]
