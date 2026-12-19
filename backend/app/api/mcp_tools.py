"""External MCP servers (OPS-70): what's configured, and calling read tools.

Write tools are refused here (403): they only run for an approved pending
action (OPS-72).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.api.security import requires
from app.core.permissions import Permission
from app.db.session import get_db
from app.models.mcp_tool_call import McpCallStatus
from app.schemas.mcp import McpServerStatus, McpToolCallCreate, McpToolCallRead
from app.services.mcp_tool_service import McpToolService

router = APIRouter(tags=["mcp"])


def get_mcp_tool_service(db: Annotated[Session, Depends(get_db)]) -> McpToolService:
    return McpToolService(db)


Service = Annotated[McpToolService, Depends(get_mcp_tool_service)]


@router.get("/mcp/servers")
@requires(Permission.INCIDENT_READ)
def list_servers(service: Service) -> list[McpServerStatus]:
    """Every server in MCP_SERVERS: reachable or not, its tools and what Incident Intelligence
    allows for each (read, write through an approved action, or not allowed)."""
    return [McpServerStatus.model_validate(server) for server in service.servers()]


@router.post(
    "/mcp/calls",
    responses={
        403: {"description": "Not an allowed read tool; the refusal is recorded"},
        404: {"description": "No such server in MCP_SERVERS"},
    },
)
@requires(Permission.TOOL_CALL)
def call_tool(data: McpToolCallCreate, service: Service) -> McpToolCallRead:
    """Call a read tool of an external server, as an engineer's check. A failed
    call (server down, tool error) is returned with status "failed"."""
    call = service.call_read(data.server, data.tool, data.arguments)
    if call.status == McpCallStatus.REFUSED:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Refused (call {call.id}): {call.error}")
    return McpToolCallRead.model_validate(call)


@router.get("/mcp/calls")
@requires(Permission.INCIDENT_READ)
def recent_calls(
    service: Service, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[McpToolCallRead]:
    """The latest external tool calls, newest first (refused ones included)."""
    return [McpToolCallRead.model_validate(call) for call in service.recent_calls(limit)]


@router.get("/mcp/calls/{call_id}", responses={404: {"description": "Not found"}})
@requires(Permission.INCIDENT_READ)
def get_call(
    call_id: Annotated[int, Path(ge=1, le=2_147_483_647)], service: Service
) -> McpToolCallRead:
    call = service.calls.get(call_id)
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"MCP tool call {call_id} not found")
    return McpToolCallRead.model_validate(call)
