"""Re-index: make Qdrant match Postgres again (IIAPP-3, ADR 0020).

Postgres is the source of truth for chunks; Qdrant holds their vectors. The two
are written one after the other, not in one transaction, so a crash between
them, a restored database backup or a wiped Qdrant volume can leave them apart.
For each configuration in use (the active one, and one being built):

1. make sure its collection exists;
2. **compare** the chunk IDs marked embedded in Postgres with the point IDs in
   Qdrant: points without a chunk are deleted; chunks without a point are
   marked not embedded;
3. **re-embed** whatever is not embedded: documents from their stored, redacted
   pages, incidents from their current profile (the same code as a rebuild,
   OPS-43). Complete sources are skipped, so running it again costs nothing.

`fresh=True` drops the collections first and embeds everything again (after
the 0032 migration, or to start over). Run it with `python -m app.scripts.reindex`.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.knowledge import EmbeddingConfig
from app.services.audit_service import AuditService
from app.services.knowledge_index_service import CONFIG_ENTITY
from app.services.reembed_service import RebuildCounts, ReembedService


@dataclass
class ReindexResult:
    config: EmbeddingConfig
    orphan_points: int  # in Qdrant without a chunk: deleted
    missing_points: int  # chunks marked embedded without a point: re-embedded
    documents: RebuildCounts
    incidents: RebuildCounts


class ReindexService:
    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.audit = AuditService(session)
        self.rebuild = ReembedService(session, self.settings, self.audit)
        self.knowledge = self.rebuild.knowledge

    def run(self, *, fresh: bool = False) -> list[ReindexResult]:
        """Re-index every configuration in use. Commits as it goes. Raises the
        embedding provider's LLMError, or VectorStoreUnavailable."""
        results = []
        for config in self.rebuild.index.index_configs():
            results.append(self.reindex(config, fresh=fresh))
        return results

    def reindex(self, config: EmbeddingConfig, *, fresh: bool = False) -> ReindexResult:
        self.knowledge.create_collection(config, fresh=fresh)
        embedded = self.knowledge.embedded_chunk_ids(config.id)
        points = self.knowledge.vectors.point_ids(config)
        orphans = points - embedded
        missing = embedded - points
        self.knowledge.vectors.delete_points(config, orphans)
        self.knowledge.mark_unembedded(sorted(missing))
        self.session.commit()

        documents = self.rebuild.rebuild_documents(config)
        incidents = self.rebuild.rebuild_incidents(config)
        result = ReindexResult(config, len(orphans), len(missing), documents, incidents)
        if orphans or missing or documents.embedded or incidents.embedded or fresh:
            self.audit.record(
                action="embedding_config.reindexed",
                entity_type=CONFIG_ENTITY,
                entity_id=config.id,
                after={
                    "fresh": fresh,
                    "orphan_points_deleted": len(orphans),
                    "missing_points": len(missing),
                    "documents_embedded": documents.embedded,
                    "incidents_embedded": incidents.embedded,
                },
                note="Qdrant brought back in line with Postgres.",
            )
            self.session.commit()
        return result
