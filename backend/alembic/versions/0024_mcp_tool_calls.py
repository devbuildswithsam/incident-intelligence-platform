"""mcp_tool_calls: every call OpsPilot makes (or refuses) to an external MCP tool (OPS-70)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-05 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcp_tool_calls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("server", sa.String(length=100), nullable=False),
        sa.Column("tool", sa.String(length=200), nullable=False),
        sa.Column("access", sa.String(length=20), nullable=False),
        sa.Column("arguments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "succeeded",
                "failed",
                "refused",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=100), nullable=False),
        sa.Column("investigation_id", sa.Integer(), nullable=True),
        sa.Column("action_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["action_id"],
            ["pending_actions.id"],
            name=op.f("fk_mcp_tool_calls_action_id_pending_actions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["investigation_id"],
            ["investigations.id"],
            name=op.f("fk_mcp_tool_calls_investigation_id_investigations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_tool_calls")),
    )
    op.create_index(
        op.f("ix_mcp_tool_calls_action_id"), "mcp_tool_calls", ["action_id"], unique=False
    )
    op.create_index(
        op.f("ix_mcp_tool_calls_created_at"), "mcp_tool_calls", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_mcp_tool_calls_investigation_id"),
        "mcp_tool_calls",
        ["investigation_id"],
        unique=False,
    )
    op.create_index(op.f("ix_mcp_tool_calls_server"), "mcp_tool_calls", ["server"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_mcp_tool_calls_server"), table_name="mcp_tool_calls")
    op.drop_index(op.f("ix_mcp_tool_calls_investigation_id"), table_name="mcp_tool_calls")
    op.drop_index(op.f("ix_mcp_tool_calls_created_at"), table_name="mcp_tool_calls")
    op.drop_index(op.f("ix_mcp_tool_calls_action_id"), table_name="mcp_tool_calls")
    op.drop_table("mcp_tool_calls")
