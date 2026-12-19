"""Model calls keep their LangSmith run ID (IIAPP-9, ADR 0029)

`llm_calls.trace_run_id`: set when the call was traced to LangSmith, so an
engineer's feedback on the report can be sent as feedback on that trace.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-19 19:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("trace_run_id", sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_calls", "trace_run_id")
