"""embedding_configs and knowledge_chunks, with pgvector (OPS-39)

Turns on the pgvector extension and adds the knowledge index (ADR 0011):
one row per embedding configuration, and one row per chunk per
configuration. The embedding column is a plain `vector` (no dimension); each
configuration's HNSW index is created at run time, when the configuration is
registered (KnowledgeRepository.create_vector_index), because it needs that
configuration's dimension.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-04 18:23:47.985011
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op


class Vector(sa.types.UserDefinedType):
    """pgvector's `vector` column type, for this migration's DDL only. (The
    `pgvector` package left with IIAPP-3: vectors now live in Qdrant.)"""

    cache_ok = True

    def get_col_spec(self, **_kw) -> str:
        return "vector"


# revision identifiers, used by Alembic.
revision: str = "0017"
down_revision: str | Sequence[str] | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The pgvector/pgvector image ships the extension; this turns it on.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "embedding_configs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("base_url", sa.String(length=500), nullable=True),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("model_version", sa.String(length=100), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("chunking_version", sa.String(length=100), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "building",
                "active",
                "retired",
                name="embedding_config_status",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_configs")),
        sa.UniqueConstraint("fingerprint", name=op.f("uq_embedding_configs_fingerprint")),
    )
    op.create_index(
        op.f("ix_embedding_configs_status"), "embedding_configs", ["status"], unique=False
    )
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("embedding_config_id", sa.Integer(), nullable=False),
        sa.Column(
            "source_type",
            sa.Enum(
                "document",
                "incident",
                "resolution",
                name="knowledge_source_type",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("section", sa.Text(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["embedding_config_id"],
            ["embedding_configs.id"],
            name=op.f("fk_knowledge_chunks_embedding_config_id_embedding_configs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_chunks")),
        sa.UniqueConstraint(
            "embedding_config_id",
            "source_type",
            "source_id",
            "chunk_index",
            name=op.f("uq_knowledge_chunks_embedding_config_id"),
        ),
    )
    op.create_index(
        "ix_knowledge_chunks_source", "knowledge_chunks", ["source_type", "source_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_chunks_source", table_name="knowledge_chunks")
    op.drop_table("knowledge_chunks")
    op.drop_index(op.f("ix_embedding_configs_status"), table_name="embedding_configs")
    op.drop_table("embedding_configs")
    op.execute("DROP EXTENSION IF EXISTS vector")
