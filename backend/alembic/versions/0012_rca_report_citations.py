"""rca_reports: citation score and check (OPS-29)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-03 23:49:22.733101
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("rca_reports", sa.Column("citation_score", sa.Float(), nullable=True))
    op.add_column(
        "rca_reports",
        sa.Column("citation_check", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("rca_reports", "citation_check")
    op.drop_column("rca_reports", "citation_score")
