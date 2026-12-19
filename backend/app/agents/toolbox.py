"""What each investigation agent may use (IIAPP-7, ADR 0027; brief 7.3).

An agent may use a tool only if **both** hold:

1. the tool is on the agent's own allow-list (`AGENT_TOOLS`): the knowledge
   agent can't call an MCP server, the critic can't call anything; and
2. the user the investigation runs for has the permission behind the tool
   (`TOOL_PERMISSIONS`): an agent never has more rights than its user. The
   job acts as whoever started it, with their current role and, for an API
   token, its scopes (app/jobs/runner.py).

A refusal is audited (`agent.tool_denied`). An optional tool that is refused
is skipped, and the report is written without it; a required one fails the
investigation with the reason (`ToolNotAllowed`).

With nobody acting (sign-in off, a script, the evaluation) only the
allow-list applies, as everywhere else (app/services/authorization.py).
"""

from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.permissions import Permission, current_principal
from app.services.audit_service import AuditService


class Tool(StrEnum):
    LOGS_READ = "logs.read"  # the incident's logs, error groups, markers
    ASK_ENGINEER = "engineer.ask"  # stop and ask the user a question
    KNOWLEDGE_SEARCH = "knowledge.search"  # the knowledge base (Qdrant)
    SIMILAR_INCIDENTS = "incidents.similar"  # past incidents and resolutions
    MCP_READ = "mcp.read"  # the read tools of configured MCP servers
    INTEGRATION_READ = "integration.read"  # Jira, Grafana, CRM reads
    MODEL_CALL = "model.call"  # the RCA model call (redacted evidence only)


# The permission a user needs for an agent to use the tool for them.
TOOL_PERMISSIONS: dict[Tool, Permission] = {
    Tool.LOGS_READ: Permission.INCIDENT_READ,
    Tool.ASK_ENGINEER: Permission.INVESTIGATION_RUN,
    Tool.KNOWLEDGE_SEARCH: Permission.KNOWLEDGE_READ,
    Tool.SIMILAR_INCIDENTS: Permission.INCIDENT_READ,
    Tool.MCP_READ: Permission.TOOL_CALL,
    Tool.INTEGRATION_READ: Permission.TOOL_CALL,
    Tool.MODEL_CALL: Permission.INVESTIGATION_RUN,
}

# Single mode: one agent does every step, so it may use every tool.
INVESTIGATOR = "investigator"
LOG_ANALYST = "log_analyst"
KNOWLEDGE_AGENT = "knowledge_agent"
TOOLS_AGENT = "tools_agent"
RCA_WRITER = "rca_writer"
CRITIC = "critic"

AGENT_TOOLS: dict[str, frozenset[Tool]] = {
    INVESTIGATOR: frozenset(Tool),
    LOG_ANALYST: frozenset({Tool.LOGS_READ, Tool.ASK_ENGINEER}),
    KNOWLEDGE_AGENT: frozenset({Tool.KNOWLEDGE_SEARCH, Tool.SIMILAR_INCIDENTS}),
    TOOLS_AGENT: frozenset({Tool.MCP_READ, Tool.INTEGRATION_READ}),
    RCA_WRITER: frozenset({Tool.LOGS_READ, Tool.MODEL_CALL}),
    CRITIC: frozenset(),  # it only reads the report and its citation check
}


class ToolNotAllowed(PermissionError):
    """A required tool was refused: the investigation can't go on."""


def refusal(session: Session, agent: str, tool: Tool, investigation_id: int) -> str | None:
    """Why `agent` may not use `tool` now (audited), or None if it may."""
    reason = None
    if tool not in AGENT_TOOLS.get(agent, frozenset()):
        reason = f"The {agent} may not use {tool} (not on its allow-list)."
    else:
        principal = current_principal()
        permission = TOOL_PERMISSIONS[tool]
        if principal is not None and not principal.can(permission):
            reason = (
                f"Not allowed: {tool} needs the permission {permission.value}, which "
                f"{principal.name} doesn't have (role {principal.role.value}, or the API "
                "token's scopes)."
            )
    if reason is not None:
        AuditService(session).record(
            action="agent.tool_denied",
            entity_type="investigation",
            entity_id=investigation_id,
            after={"agent": agent, "tool": tool.value},
            note=reason,
        )
        session.commit()  # kept even if the step then fails
    return reason


def require(session: Session, agent: str, tool: Tool, investigation_id: int) -> None:
    """Raise ToolNotAllowed (audited) unless `agent` may use `tool`."""
    reason = refusal(session, agent, tool, investigation_id)
    if reason is not None:
        raise ToolNotAllowed(reason)
