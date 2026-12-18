"""documents.title_given (OPS-59)

Whether the uploader typed the document's title. When they didn't, the
ingestion job replaces the file-name title with the document's own heading
(taken from the redacted text). Existing rows count as "given", so their
titles never change.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-05 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("title_given", sa.Boolean(), server_default=sa.true(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("documents", "title_given")
