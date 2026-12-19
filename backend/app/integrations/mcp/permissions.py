"""Which external MCP tools Incident Intelligence may call, and how (OPS-70, ADR 0015).

Pure rules, no I/O, so they're easy to test and to read:

- **Only listed tools.** A tool that isn't in the server's `read_tools` or
  `write_tools` setting is `not_allowed`, even if the server offers it.
- **The stricter label wins.** A tool listed as a read tool whose server says
  it is *not* read-only (`readOnlyHint: false`) is treated as a write tool,
  and System status shows why. A server's hint can take read access away;
  it can never grant it (only Incident Intelligence's settings do). A server that says
  nothing about a tool leaves the setting in charge.
- **Write tools** are never called directly: only through an approved
  pending action (OPS-72).
"""

from dataclasses import dataclass
from enum import StrEnum

from app.core.config import McpServerSetting


class Access(StrEnum):
    READ = "read"  # Incident Intelligence may call it (an investigation, an engineer's test call)
    WRITE = "write"  # only through an approved pending action
    NOT_ALLOWED = "not_allowed"  # not in the settings: never called


@dataclass(frozen=True)
class Permission:
    access: Access
    warning: str | None = None  # why Incident Intelligence is stricter than the settings


def classify(server: McpServerSetting, tool: str, read_only_hint: bool | None) -> Permission:
    if tool in server.write_tools:
        return Permission(Access.WRITE)
    if tool in server.read_tools:
        if read_only_hint is False:
            return Permission(
                Access.WRITE,
                "Listed as a read tool, but the server says it changes things: "
                "treated as a write tool.",
            )
        return Permission(Access.READ)
    return Permission(Access.NOT_ALLOWED)
