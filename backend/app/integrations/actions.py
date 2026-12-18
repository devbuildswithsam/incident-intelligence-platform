"""Executing approved actions in outside systems (OPS-31).

The rule: an external write happens **only** for an approved pending action.

It is enforced by types, not just by an `if`:

- an ActionExecutor's `execute` takes an `ApprovedAction`, not an id or a
  PendingAction;
- an `ApprovedAction` can't be built by hand. Its constructor needs a private
  token that only `ApprovedAction.from_action` has, and `from_action` refuses
  any action whose status isn't "approved".

So code that wants to write somewhere has to go through the approval check.
Executors: the mock (writes nothing, returns a fake reference) for ITSM
actions and for Jira when it isn't configured, the Jira Cloud executor for an
approved `jira_defect` with JIRA_ADAPTER=real (OPS-77), and
`McpWriteExecutor` (app/services/mcp_tool_service.py) for external MCP write
tools (OPS-72), which `ActionService.execute` picks.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

from app.models.pending_action import ActionStatus, ActionType, PendingAction

_TOKEN = object()  # only this module can build an ApprovedAction


class NotApproved(PermissionError):
    """Something tried to execute an action that isn't approved."""


@dataclass(frozen=True)
class ApprovedAction:
    action_id: int
    incident_id: int
    type: ActionType
    target_system: str
    payload: dict[str, Any]
    approved_by: str
    _token: object = field(repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        if self._token is not _TOKEN:
            raise NotApproved("Use ApprovedAction.from_action(): it checks the approval.")

    @classmethod
    def from_action(cls, action: PendingAction) -> "ApprovedAction":
        if action.status != ActionStatus.APPROVED or not action.approved_by:
            raise NotApproved(
                f"Action {action.id} is {action.status}; only approved actions can be executed."
            )
        return cls(
            action_id=action.id,
            incident_id=action.incident_id,
            type=action.type,
            target_system=action.target_system,
            payload=dict(action.payload),
            approved_by=action.approved_by,
            _token=_TOKEN,
        )


class ActionExecutor(Protocol):
    name: str

    def execute(self, action: ApprovedAction) -> dict[str, Any]:
        """Do the write. Return what the outside system answered (stored on the action)."""
        ...


_PREFIX = {
    ActionType.WORK_NOTE: "WN",
    ActionType.JIRA_DEFECT: "DEF",
    ActionType.INCIDENT_UPDATE: "UPD",
}


class MockActionExecutor:
    """Writes nothing; answers like a real system would. Keeps a list for tests."""

    name = "mock"

    def __init__(self) -> None:
        self.executed: list[ApprovedAction] = []

    def execute(self, action: ApprovedAction) -> dict[str, Any]:
        if not isinstance(action, ApprovedAction):  # belt and braces for duck typing
            raise NotApproved("The executor only accepts an ApprovedAction.")
        self.executed.append(action)
        return {
            "external_ref": f"MOCK-{_PREFIX[action.type]}-{action.action_id}",
            "target_system": action.target_system,
            "message": f"Mock {action.target_system}: {action.type} recorded, nothing was sent.",
        }


_mock = MockActionExecutor()


def get_executor(target_system: str, transport: Any = None) -> ActionExecutor:
    """The executor for a target system.

    - Jira (OPS-77): with JIRA_ADAPTER=real and its settings complete, the
      Jira Cloud executor (it creates the issue in JIRA_DEFECT_PROJECT).
      Off, mock or not configured: the mock, as before.
    - Everything else: the mock.
    """
    if target_system == "jira":
        # Imported here: the Jira module imports this one.
        from app.core.config import get_settings
        from app.integrations.adapters import registry
        from app.integrations.adapters.jira.write import JiraDefectExecutor
        from app.integrations.http import urllib_transport

        settings = get_settings()
        if registry.mode("jira", settings) == "real" and not registry.missing_settings(
            "jira", settings
        ):
            return JiraDefectExecutor(settings, transport or urllib_transport)
    return _mock
