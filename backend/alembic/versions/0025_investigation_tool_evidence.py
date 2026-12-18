"""investigations.tool_evidence (OPS-71)

Which external tool results (EV-TOOL-<id>) the model was shown, which were
left out for lack of room, and the size budget. NULL when the investigation
called no external tools.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-05 22:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0025"
down_revision: str | Sequence[str] | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "investigations",
        sa.Column("tool_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("investigations", "tool_evidence")
