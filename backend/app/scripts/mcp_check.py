"""Call an MCP server like an AI client would, and print what it offers (OPS-68).

    python -m app.scripts.mcp_check                         # our own server on MCP_SERVER_PORT
    python -m app.scripts.mcp_check --url http://mcp:8001/mcp   # from another container
    python -m app.scripts.mcp_check --call search_incidents '{"limit": 3}'

Incident Intelligence's own server needs a personal API token when sign-in is on (OPS-88).
Create one on the Account page, then pass it in the environment (not as an
argument, which shows up in shell history and the process list):

    $env:INCIDENT_INTEL_TOKEN = "opk_..."      # Git Bash: export INCIDENT_INTEL_TOKEN=opk_...
    python -m app.scripts.mcp_check

Lists the tools (read-only ones marked), then optionally calls one and
prints its JSON result. Exits with 1 if the server can't be reached or the
call fails.

It calls **read-only tools only** (the server's `readOnlyHint`). A write tool
runs only for an approved pending action, in the app (OPS-72), never from here.
"""

import argparse
import json
import os
import sys
from contextlib import AsyncExitStack
from typing import Any  # a URL, or a server object in tests

import anyio
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from app.core.config import get_settings


async def check(url: Any, tool: str | None, arguments: dict, token: str | None = None) -> int:
    async with AsyncExitStack() as stack:
        target = url
        if token and isinstance(url, str):
            # An HTTP client that sends the token as a Bearer header.
            headers = {"Authorization": f"Bearer {token}"}
            http = await stack.enter_async_context(create_mcp_http_client(headers=headers))
            target = streamable_http_client(url, http_client=http)
        client = await stack.enter_async_context(Client(target))
        return await _list_and_call(client, tool, arguments)


async def _list_and_call(client: Client, tool: str | None, arguments: dict) -> int:
    info = client.server_info
    print(f"Connected to {info.name if info else '?'} {info.version if info else ''}".strip())
    read_only_tools = set()
    for item in (await client.list_tools()).tools:
        read_only = bool(item.annotations and item.annotations.read_only_hint)
        if read_only:
            read_only_tools.add(item.name)
        print(f"  {'read ' if read_only else 'WRITE'}  {item.name}")
    if tool is None:
        return 0
    if tool not in read_only_tools:
        print(
            f"Not calling {tool}: only read-only tools are called from here. "
            "Write tools run through an approved action in Incident Intelligence.",
            file=sys.stderr,
        )
        return 1
    result = await client.call_tool(tool, arguments)
    if result.is_error:
        print(f"{tool} failed: {result.content[0].text}", file=sys.stderr)
        return 1
    print(json.dumps(result.structured_content, indent=2, ensure_ascii=False))
    return 0


def innermost(error: BaseException) -> BaseException:
    """The first real error inside (possibly nested) exception groups."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return error


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="List (and call) an MCP server's tools.")
    parser.add_argument(
        "--url",
        default=f"http://127.0.0.1:{settings.mcp_server_port}/mcp",
        help="the server's streamable HTTP URL (default: Incident Intelligence's on this machine)",
    )
    parser.add_argument("--call", metavar="TOOL", help="call this tool")
    parser.add_argument("arguments", nargs="?", default="{}", help="the tool's arguments (JSON)")
    args = parser.parse_args()
    token = os.environ.get("INCIDENT_INTEL_TOKEN") or None
    try:
        code = anyio.run(check, args.url, args.call, json.loads(args.arguments), token)
    except Exception as error:  # noqa: BLE001  (a CLI: report, don't crash)
        print(f"Couldn't use {args.url}: {innermost(error)}", file=sys.stderr)
        if not token:
            print(
                "If this is our own MCP server with sign-in on, it needs a personal API "
                "token: create one on the Account page and set INCIDENT_INTEL_TOKEN.",
                file=sys.stderr,
            )
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
