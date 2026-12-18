"""Pending actions for external MCP write tools (OPS-72)

pending_actions.type gets a new value, "mcp_tool": an engineer drafts a call
to an MCP write tool (e.g. acknowledge an alert), and it runs only once
approved. The column is VARCHAR + CHECK, so the CHECK rule is replaced by hand.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-05 22:40:00.000000
"""

from collections.abc import Sequence

from sqlalchemy.sql.elements import conv

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0026"
down_revision: str | Sequence[str] | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TYPES = ("work_note", "jira_defect", "incident_update")
# conv(): the name is final, not run through the naming convention again.
TYPE_CHECK = conv("ck_pending_actions_type")


def _replace(types: tuple[str, ...]) -> None:
    op.drop_constraint(TYPE_CHECK, "pending_actions", type_="check")
    op.create_check_constraint(
        TYPE_CHECK, "pending_actions", "type IN (" + ", ".join(f"'{t}'" for t in types) + ")"
    )


def upgrade() -> None:
    _replace((*TYPES, "mcp_tool"))


def downgrade() -> None:
    # The old schema can't hold an MCP tool action: those drafts are removed
    # (their tool calls keep their audit trail; mcp_tool_calls.action_id is SET NULL).
    op.execute("DELETE FROM pending_actions WHERE type = 'mcp_tool'")
    _replace(TYPES)
