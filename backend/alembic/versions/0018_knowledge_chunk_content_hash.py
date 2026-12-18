"""knowledge_chunks.content_hash (OPS-41)

The SHA-256 of the text that was embedded. Incident profiles are embedded
again only when their text (and so this hash) changes.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-04 20:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "knowledge_chunks", sa.Column("content_hash", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("knowledge_chunks", "content_hash")
