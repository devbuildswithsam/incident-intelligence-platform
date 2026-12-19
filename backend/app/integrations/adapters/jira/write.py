"""Creating a Jira issue for an approved `jira_defect` action (OPS-77).

This is Incident Intelligence's first real external write, so it follows the approval rule
exactly (OPS-31, ADR 0016):

- `JiraDefectExecutor.execute` takes an `ApprovedAction`, which only
  `ApprovedAction.from_action` can build, and only for an approved action.
- `get_executor` (app/integrations/actions.py) is the only place that builds
  this executor, and `ActionService.execute` is its only caller.
- A test reads the code to check that nothing else sends a write request to
  Jira.

The issue goes to JIRA_DEFECT_PROJECT (one of JIRA_PROJECTS). The text is
sent exactly as the engineer approved it, plus one line saying where it came
from. The priority is written into the description rather than Jira's
priority field, whose values differ per site.
"""

import re
from typing import Any
from urllib.parse import urlparse

from app.core.config import Settings
from app.integrations.actions import ApprovedAction, NotApproved
from app.integrations.adapters.jira.real import JiraCloudAdapter
from app.integrations.http import IntegrationError, Transport
from app.models.pending_action import ActionType

LABEL = re.compile(r"[^A-Za-z0-9_.-]+")  # Jira labels can't contain spaces


def adf_document(text: str) -> dict[str, Any]:
    """Plain text as Atlassian Document Format: one paragraph per line."""
    paragraphs = [
        {"type": "paragraph", "content": [{"type": "text", "text": line}]}
        for line in text.splitlines()
        if line.strip()
    ]
    return {"type": "doc", "version": 1, "content": paragraphs or [{"type": "paragraph"}]}


def labels(values: list[str]) -> list[str]:
    cleaned = [
        LABEL.sub("-", value).strip("-")[:255] for value in ["incident-intelligence", *values]
    ]
    return list(dict.fromkeys(label for label in cleaned if label))[:10]


class JiraDefectExecutor:
    """Runs an approved `jira_defect` action in Jira Cloud."""

    name = "jira"

    def __init__(self, settings: Settings, transport: Transport) -> None:
        self.reader = JiraCloudAdapter(settings, transport)  # same URL, auth and timeout
        self.project = settings.jira_defect_project
        self.issue_type = settings.jira_defect_issue_type
        self.host = urlparse(self.reader.base).netloc

    def execute(self, action: ApprovedAction) -> dict[str, Any]:
        if not isinstance(action, ApprovedAction):  # belt and braces for duck typing
            raise NotApproved("The executor only accepts an ApprovedAction.")
        if action.type != ActionType.JIRA_DEFECT:
            raise NotApproved(
                f"The Jira executor only runs jira_defect actions, not {action.type}."
            )
        if not self.project:
            raise IntegrationError("JIRA_DEFECT_PROJECT isn't set: no issue was created.")
        payload = action.payload
        text = str(payload.get("description") or "")
        if payload.get("priority"):
            text = f"Priority (Incident Intelligence): {payload['priority']}\n{text}"
        text += (
            f"\nCreated by Incident Intelligence from pending action #{action.action_id} "
            f"(incident {action.incident_id}), approved by {action.approved_by}."
        )
        answer = self.reader._call(
            "POST",
            "/issue",
            json_body={
                "fields": {
                    "project": {"key": self.project},
                    "issuetype": {"name": self.issue_type},
                    "summary": str(payload.get("summary") or "")[:255],
                    "description": adf_document(text),
                    "labels": labels([str(label) for label in payload.get("labels") or []]),
                }
            },
        )
        key = str((answer or {}).get("key") or "")
        if not key.startswith(f"{self.project}-"):
            raise IntegrationError(f"Jira answered without an issue key of {self.project}.")
        return {
            "external_ref": key,
            "target_system": "jira",
            "url": f"{self.reader.base}/browse/{key}",
            "message": f"Created {key} in {self.project} on {self.host}.",
        }
