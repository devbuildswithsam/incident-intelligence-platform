"""knowledge_chunks without vectors: they live in Qdrant now (IIAPP-3)

Drops the pgvector `embedding` column and the per-configuration HNSW indexes
(`ix_knowledge_chunks_hnsw_cfg_<id>`). A chunk's `embedded_at` now says that its
vectors are in Qdrant (ADR 0020). The pgvector extension stays installed; the
final clean-up (IIAPP-11) squashes the migrations.

After upgrading an existing database, rebuild the vectors:
`python -m app.scripts.reindex`.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-19 06:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0032"
down_revision: str | Sequence[str] | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE name text;
        BEGIN
            FOR name IN
                SELECT indexname FROM pg_indexes
                WHERE tablename = 'knowledge_chunks'
                  AND indexname LIKE 'ix\\_knowledge\\_chunks\\_hnsw\\_cfg\\_%'
            LOOP
                EXECUTE format('DROP INDEX IF EXISTS %I', name);
            END LOOP;
        END $$;
        """
    )
    op.drop_column("knowledge_chunks", "embedding")
    # Vectors stored in Postgres are gone: no chunk is embedded until reindexed.
    op.execute("UPDATE knowledge_chunks SET embedded_at = NULL")


def downgrade() -> None:
    # The column comes back empty: re-embed after downgrading.
    op.execute("ALTER TABLE knowledge_chunks ADD COLUMN embedding vector")
