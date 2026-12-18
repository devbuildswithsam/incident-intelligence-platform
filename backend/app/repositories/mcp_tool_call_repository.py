"""Database queries for MCP tool calls (OPS-70). Insert and read only."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.mcp_tool_call import McpToolCall


class McpToolCallRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, call: McpToolCall) -> McpToolCall:
        self.session.add(call)
        self.session.flush()  # the ID is known now (it's the evidence ID)
        return call

    def get(self, call_id: int) -> McpToolCall | None:
        return self.session.get(McpToolCall, call_id)

    def recent(self, limit: int = 20) -> list[McpToolCall]:
        statement = select(McpToolCall).order_by(McpToolCall.id.desc()).limit(limit)
        return list(self.session.scalars(statement))

    def list_for_investigation(self, investigation_id: int) -> list[McpToolCall]:
        statement = (
            select(McpToolCall)
            .where(McpToolCall.investigation_id == investigation_id)
            .order_by(McpToolCall.id)
        )
        return list(self.session.scalars(statement))
