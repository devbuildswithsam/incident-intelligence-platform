"""investigations.retrieval (OPS-42)

What the investigation's "search knowledge" and "find similar incidents"
steps found, and which passages and past incidents went into its evidence
pack (a redacted snapshot of exactly what the model was shown).

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-04 22:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "investigations",
        sa.Column("retrieval", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("investigations", "retrieval")
