"""The one place Incident Intelligence calls external MCP tools (OPS-70, ADR 0015).

- `servers()`: every configured server, whether it answers, its tools, and
  what Incident Intelligence allows for each (System status).
- `call_read(...)`: call a **read** tool. Anything else is refused before a
  byte is sent: unlisted tools, write tools, and read tools the server says
  change things.
- `call_write(action)`: call a **write** tool, and only for an
  `ApprovedAction` (OPS-72). That type can't be built without passing the
  approval check (app/integrations/actions.py), and `McpWriteExecutor`, used
  by `ActionService.execute`, is its only caller (a test checks this).

Every call, refused ones included, gets a row in `mcp_tool_calls` and an
audit event. Arguments and answers are **redacted** before they are stored,
and the answer is shortened to MCP_RESULT_MAX_CHARS. Tool answers are
untrusted data, like log lines.
"""

import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import McpServerSetting, get_settings
from app.core.errors import NotFoundError
from app.core.permissions import Permission
from app.core.request_context import current_actor
from app.integrations.actions import ApprovedAction, NotApproved
from app.integrations.mcp import client
from app.integrations.mcp.client import McpUnavailable, ToolInfo
from app.integrations.mcp.permissions import Access, classify
from app.models.mcp_tool_call import McpCallStatus, McpToolCall
from app.models.pending_action import ActionType
from app.preprocessing.redaction import Redactor, drop_partial_placeholder
from app.repositories.mcp_tool_call_repository import McpToolCallRepository
from app.services.audit_service import AuditService
from app.services.authorization import authorize

UNREACHABLE = "Unreachable: "  # how a failed call's error starts when the server didn't answer


class _Refused(PermissionError):
    pass


class McpWriteFailed(RuntimeError):
    """The write tool was refused, didn't answer or answered with an error.
    Raised so the action is marked failed; the call is recorded either way."""

    def __init__(self, call: McpToolCall) -> None:
        self.call = call
        super().__init__(f"{call.evidence_id} {call.status}: {call.error}")


def shorten(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return drop_partial_placeholder(text[: limit - 1]).rstrip() + "…", True


class McpToolService:
    def __init__(self, session: Session, actor: str | None = None) -> None:
        self.session = session
        self.settings = get_settings()
        self.actor = actor or current_actor()
        self.calls = McpToolCallRepository(session)

    # --- registry -------------------------------------------------------------------

    def server(self, name: str) -> McpServerSetting:
        for server in self.settings.mcp_servers:
            if server.name == name:
                return server
        raise NotFoundError("MCP server", name)

    def servers(self) -> list[dict[str, Any]]:
        """Ask every configured server for its tools (each within the timeout)."""
        return [self._server_status(server) for server in self.settings.mcp_servers]

    def _server_status(self, server: McpServerSetting) -> dict[str, Any]:
        status: dict[str, Any] = {
            "name": server.name,
            "transport": "http" if server.url else "stdio",
            "target": server.url or " ".join(server.command or [])[:200],
            "reachable": False,
            "error": None,
            "tools": [],
        }
        try:
            offered = client.list_tools(server, self.settings.mcp_call_timeout_seconds)
        except McpUnavailable as error:
            status["error"] = str(error)
            offered = []
        else:
            status["reachable"] = True
        names = {tool.name for tool in offered}
        tools = [self._tool_status(server, tool) for tool in offered]
        # Tools the settings list but the server doesn't offer: likely a typo.
        for missing in [*server.read_tools, *server.write_tools]:
            if missing not in names and status["reachable"]:
                tools.append(
                    {
                        **self._tool_status(server, ToolInfo(missing, "", None)),
                        "offered": False,
                        "warning": "Listed in MCP_SERVERS, but the server doesn't offer it.",
                    }
                )
        status["tools"] = tools
        return status

    @staticmethod
    def _tool_status(server: McpServerSetting, tool: ToolInfo) -> dict[str, Any]:
        permission = classify(server, tool.name, tool.read_only_hint)
        return {
            "name": tool.name,
            # The server's own words: untrusted, shown to engineers only.
            "description": tool.description[:500],
            "read_only_hint": tool.read_only_hint,
            "access": permission.access.value,
            "warning": permission.warning,
            "offered": True,
        }

    # --- calls ----------------------------------------------------------------------

    def call_read(
        self,
        server_name: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
        *,
        investigation_id: int | None = None,
    ) -> McpToolCall:
        """Call a read tool. Returns the recorded call (succeeded, failed or
        refused); it never raises for a refusal or an unreachable server.
        The acting user must have tool:call (IIAPP-6): an agent acts on behalf
        of the user who started it, never with more rights."""
        authorize(self.session, Permission.TOOL_CALL, f"call {server_name}/{tool}")
        server = self.server(server_name)
        arguments = arguments or {}
        redactor = Redactor.from_settings(self.settings)
        record = McpToolCall(
            server=server.name,
            tool=tool,
            access=classify(server, tool, None).access.value,
            arguments=redactor.redact_value(arguments),
            actor=self.actor,
            investigation_id=investigation_id,
            truncated=False,
            duration_ms=0,
        )
        if tool not in server.read_tools:
            reason = (
                "Write tools are only called for an approved action."
                if tool in server.write_tools
                else f"{tool!r} isn't in {server.name}'s read_tools (MCP_SERVERS)."
            )
            return self._save(record, McpCallStatus.REFUSED, error=reason)

        def check(info: ToolInfo | None) -> None:
            if info is None:
                raise _Refused(f"{server.name} doesn't offer {tool!r}.")
            permission = classify(server, tool, info.read_only_hint)
            if permission.access != Access.READ:
                record.access = permission.access.value
                raise _Refused(permission.warning or "Not a read tool.")

        return self._invoke(server, record, arguments, check, redactor)

    def call_write(self, action: ApprovedAction) -> McpToolCall:
        """Call a write tool for an approved action. The call is recorded (not
        committed: the caller's transaction covers the action and the call)."""
        if not isinstance(action, ApprovedAction) or action.type != ActionType.MCP_TOOL:
            raise NotApproved("MCP write tools run only for an approved MCP tool action.")
        payload = action.payload
        server = self.server(payload["server"])
        tool = payload["tool"]
        arguments = payload.get("arguments") or {}
        redactor = Redactor.from_settings(self.settings)
        record = McpToolCall(
            server=server.name,
            tool=tool,
            access=Access.WRITE.value,
            arguments=redactor.redact_value(arguments),
            actor=self.actor,
            action_id=action.action_id,
            truncated=False,
            duration_ms=0,
        )
        # The settings can change between approval and execution: check again.
        if tool not in server.write_tools:
            self._save(
                record,
                McpCallStatus.REFUSED,
                error=f"{tool!r} isn't in {server.name}'s write_tools (MCP_SERVERS) any more.",
                commit=False,
            )
            raise McpWriteFailed(record)

        def check(info: ToolInfo | None) -> None:
            if info is None:
                raise _Refused(f"{server.name} doesn't offer {tool!r}.")

        call = self._invoke(server, record, arguments, check, redactor, commit=False)
        if call.status != McpCallStatus.SUCCEEDED:
            raise McpWriteFailed(call)
        return call

    def _invoke(
        self,
        server: McpServerSetting,
        record: McpToolCall,
        arguments: dict[str, Any],
        check: Callable[[ToolInfo | None], None],
        redactor: Redactor,
        *,
        commit: bool = True,
    ) -> McpToolCall:
        """The one place `client.call_tool` runs. Records the outcome."""
        started = time.monotonic()
        try:
            answer = client.call_tool(
                server, record.tool, arguments, self.settings.mcp_call_timeout_seconds, check
            )
        except _Refused as refusal:
            return self._save(
                record, McpCallStatus.REFUSED, error=str(refusal), started=started, commit=commit
            )
        except McpUnavailable as error:
            return self._save(
                record,
                McpCallStatus.FAILED,
                error=f"{UNREACHABLE}{error}",
                started=started,
                commit=commit,
            )

        # Redact the whole answer, then shorten it. (Shortening first could cut
        # an email address in half, and half an address isn't caught.) A huge
        # answer is cut generously first so redaction stays cheap.
        limit = self.settings.mcp_result_max_chars
        text = redactor.redact(answer.text[: limit * 4]).text
        text, truncated = shorten(text, limit)
        if answer.is_error:
            return self._save(
                record, McpCallStatus.FAILED, error=text[:1000], started=started, commit=commit
            )
        record.result, record.truncated = text, truncated
        return self._save(record, McpCallStatus.SUCCEEDED, started=started, commit=commit)

    def recent_calls(self, limit: int = 20) -> list[McpToolCall]:
        return self.calls.recent(max(1, min(limit, 100)))

    def _save(
        self,
        record: McpToolCall,
        status: McpCallStatus,
        *,
        error: str | None = None,
        started: float | None = None,
        commit: bool = True,
    ) -> McpToolCall:
        record.status = status
        record.error = error
        if started is not None:
            record.duration_ms = int((time.monotonic() - started) * 1000)
        self.calls.add(record)
        AuditService(self.session, actor=self.actor).record(
            action="mcp.external_tool_called",
            entity_type="mcp_tool_call",
            entity_id=str(record.id),
            after={
                "server": record.server,
                "tool": record.tool,
                "access": record.access,
                "status": status.value,
                "investigation_id": record.investigation_id,
                "action_id": record.action_id,
            },
        )
        if commit:
            self.session.commit()
        return record


class McpWriteExecutor:
    """The ActionExecutor for MCP tool actions (OPS-72). `ActionService.execute`
    hands it an `ApprovedAction`; a failed call raises, so the action fails."""

    name = "mcp"

    def __init__(self, session: Session, actor: str) -> None:
        self.tools = McpToolService(session, actor)

    def execute(self, action: ApprovedAction) -> dict[str, Any]:
        call = self.tools.call_write(action)
        return {
            "external_ref": call.evidence_id,
            "target_system": f"mcp:{call.server}",
            "message": f"{call.server} ran {call.tool}.",
            "result": call.result,
            "truncated": call.truncated,
        }
