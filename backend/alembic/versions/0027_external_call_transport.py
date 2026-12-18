"""mcp_tool_calls.transport: MCP tool calls and integration reads (OPS-75)

Since P7 the call log also holds reads by the integration adapters (Jira,
Grafana, CRM; ADR 0016). `transport` tells them apart: "mcp" (every existing
row) or "rest".

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-05 23:55:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0027"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mcp_tool_calls",
        sa.Column("transport", sa.String(length=10), server_default="mcp", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("mcp_tool_calls", "transport")
