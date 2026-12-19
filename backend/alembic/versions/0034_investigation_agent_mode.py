"""Investigations remember their agent mode (IIAPP-7, ADR 0027)

`investigations.agent_mode`: "single" (one agent, step by step) or "multi"
(a supervisor and specialist agents). Existing investigations were single.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-19 16:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "investigations",
        sa.Column("agent_mode", sa.String(10), nullable=False, server_default="single"),
    )
    op.create_check_constraint(
        "investigation_agent_mode", "investigations", "agent_mode IN ('single', 'multi')"
    )


def downgrade() -> None:
    op.drop_constraint("investigation_agent_mode", "investigations", type_="check")
    op.drop_column("investigations", "agent_mode")
