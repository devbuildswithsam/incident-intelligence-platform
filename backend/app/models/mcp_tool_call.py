"""The `mcp_tool_calls` table: one row per call Incident Intelligence made (or refused) to
another system: an external MCP server's tool (OPS-70, ADR 0015) or, since
P7, an integration adapter such as Jira or Grafana (`transport` "rest",
ADR 0016; `server` is then the integration's name and `tool` the operation).
The table keeps its first name to avoid a risky rename.

What was asked, of which server, whether it was allowed, how long it took
and the answer, **shortened and redacted**: nothing unredacted is stored.
A row's ID is also its evidence ID, `EV-TOOL-<id>` (OPS-71), so a report can
cite what a tool said.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class McpCallStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # the server couldn't be reached, timed out, or the tool failed
    REFUSED = "refused"  # Incident Intelligence's permission rules said no; nothing was sent


class McpToolCall(Base):
    __tablename__ = "mcp_tool_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # "mcp" (an MCP server's tool) or "rest" (an integration adapter, P7).
    transport: Mapped[str] = mapped_column(String(10), default="mcp", server_default="mcp")
    server: Mapped[str] = mapped_column(String(100), index=True)
    tool: Mapped[str] = mapped_column(String(200))
    # "read", "write" or "not_allowed": how we classed the tool when it was called.
    access: Mapped[str] = mapped_column(String(20))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # redacted
    status: Mapped[McpCallStatus] = mapped_column(
        Enum(
            McpCallStatus,
            name="status",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        )
    )
    # Why it failed or was refused (never a secret, never the raw result).
    error: Mapped[str | None] = mapped_column(Text)
    # The tool's answer as text (JSON when the tool returned structured data),
    # redacted and shortened to MCP_RESULT_MAX_CHARS.
    result: Mapped[str | None] = mapped_column(Text)
    truncated: Mapped[bool] = mapped_column(default=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    actor: Mapped[str] = mapped_column(String(100))
    # What the call was for, when it was part of one (OPS-71, OPS-72).
    investigation_id: Mapped[int | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), index=True
    )
    action_id: Mapped[int | None] = mapped_column(
        ForeignKey("pending_actions.id", ondelete="SET NULL"), index=True
    )

    @property
    def evidence_id(self) -> str:
        return f"EV-TOOL-{self.id}"

    def __repr__(self) -> str:
        return f"<McpToolCall {self.id} {self.server}/{self.tool} {self.status}>"
