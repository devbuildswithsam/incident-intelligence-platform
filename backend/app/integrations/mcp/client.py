"""Talking to external MCP servers (OPS-70, ADR 0015).

The only module that opens MCP connections. It knows the protocol, nothing
about permissions or the database: `McpToolService` decides whether a call
may happen and records it.

The SDK is async; Incident Intelligence's services and worker are sync. Each use runs in
its own `anyio.run(...)`: connect, do the work, disconnect, all within
MCP_CALL_TIMEOUT_SECONDS. That is simple and stateless, and safe in the
worker and in sync FastAPI routes (they run in a thread with no event loop).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import anyio
from mcp import Client, StdioServerParameters

from app.core.config import McpServerSetting


class McpUnavailable(Exception):
    """The server couldn't be reached, didn't answer in time, or broke the protocol."""


@dataclass(frozen=True)
class ToolInfo:
    """A tool as the server describes it. The description is untrusted text:
    it's shown to engineers, never given to a model as instructions."""

    name: str
    description: str
    read_only_hint: bool | None  # None: the server didn't say


@dataclass(frozen=True)
class ToolAnswer:
    is_error: bool
    text: str  # JSON when the tool returned structured data, else its text


def connect_target(server: McpServerSetting) -> Any:
    """What `Client(...)` connects to: a URL (streamable HTTP) or a command (stdio).
    Tests replace this function to connect to a server object in-process."""
    if server.url:
        return server.url
    command, *args = server.command or []
    return StdioServerParameters(command=command, args=args)


def _tool_info(tool) -> ToolInfo:
    annotations = tool.annotations
    return ToolInfo(
        name=tool.name,
        description=" ".join((tool.description or "").split()),  # docstring line breaks
        read_only_hint=annotations.read_only_hint if annotations else None,
    )


def _answer_text(result) -> str:
    if result.structured_content is not None:
        return json.dumps(result.structured_content, ensure_ascii=False, default=str)
    parts = [getattr(item, "text", None) or f"[{item.type}]" for item in result.content]
    return "\n".join(parts)


def _run(server: McpServerSetting, timeout: float, work: Callable) -> Any:
    async def main():
        with anyio.fail_after(timeout):
            async with Client(connect_target(server)) as client:
                return await work(client)

    try:
        return anyio.run(main)
    except Exception as error:  # noqa: BLE001  (network, protocol, crashed server: "unavailable")
        real = _unwrap(error)
        if isinstance(real, McpUnavailable | PermissionError):
            raise real from None  # a permission check inside `work` said no
        if isinstance(real, TimeoutError):
            raise McpUnavailable(f"{server.name} didn't answer within {timeout:g} s") from error
        text = str(real).strip() or type(real).__name__
        raise McpUnavailable(f"{server.name}: {text[:300]}") from error


def _unwrap(error: BaseException) -> BaseException:
    """anyio wraps errors raised inside task groups; find the first real one."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return error


def list_tools(server: McpServerSetting, timeout: float) -> list[ToolInfo]:
    async def work(client):
        return [_tool_info(tool) for tool in (await client.list_tools()).tools]

    return _run(server, timeout, work)


def call_tool(
    server: McpServerSetting,
    tool: str,
    arguments: dict[str, Any],
    timeout: float,
    check: Callable[[ToolInfo | None], None],
) -> ToolAnswer:
    """List the tools, let `check` see how the server describes this one (it
    raises PermissionError to stop), then call it. One connection for both, so
    the description checked is the one of the server that answers."""

    async def work(client):
        tools = {tool.name: _tool_info(tool) for tool in (await client.list_tools()).tools}
        check(tools.get(tool))
        result = await client.call_tool(tool, arguments)
        return ToolAnswer(is_error=bool(result.is_error), text=_answer_text(result))

    return _run(server, timeout, work)
