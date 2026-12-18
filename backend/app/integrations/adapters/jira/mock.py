"""The mock Jira adapter (OPS-76): fictional issues, no account, no network.

It follows the same rules as the real adapter (configured projects, time
window, keywords) so a demo behaves like the real thing. Matching is simple:
an issue matches when it contains one of the system's words (or, without a
system, of the text's); the issues with the most matching keywords come
first, then the newest.
"""

from datetime import datetime
from typing import Any

from app.core.config import Settings
from app.integrations.adapters.base import IncidentFacts, Read
from app.integrations.adapters.jira import common
from app.integrations.adapters.jira.data import ISSUES, MockIssue
from app.integrations.http import IntegrationError, Transport

MOCK_PROJECT = "OPSDEMO"


def _issue(issue: MockIssue, *, with_comments: bool = False) -> dict[str, Any]:
    shaped: dict[str, Any] = {
        "key": issue.key,
        "summary": issue.summary,
        "type": issue.type,
        "status": issue.status,
        "resolution": issue.resolution,
        "created": issue.created,
        "resolved": issue.resolved,
        "labels": list(issue.labels),
        "components": list(issue.components),
        "description": common.excerpt(
            issue.description,
            common.EXCERPT_CHARS if with_comments else common.SEARCH_EXCERPT_CHARS,
        ),
        "url": None,  # the mock has no web page
    }
    if with_comments:
        shaped["comments"] = [common.excerpt(c, common.COMMENT_CHARS) for c in issue.comments[-3:]]
    return shaped


def _words(issue: MockIssue) -> set[str]:
    text = " ".join([issue.summary, issue.description, *issue.labels, *issue.components])
    return set(common.WORD.findall(text.lower()))


class MockJiraAdapter:
    name = "jira"
    mode = "mock"
    operations = common.OPERATIONS

    def __init__(self, settings: Settings, transport: Transport | None = None) -> None:
        self.projects = list(settings.jira_projects) or [MOCK_PROJECT]
        self.lookback_days = settings.jira_lookback_days
        self.max_results = settings.jira_max_results

    def check(self) -> str:
        return f"Mock Jira: {len(ISSUES)} fictional issues in {MOCK_PROJECT}"

    def read(self, operation: str, arguments: dict[str, Any]) -> Any:
        if operation == "search_issues":
            return self._search(arguments)
        if operation == "get_issue":
            key = common.check_key(arguments, self.projects)
            for issue in ISSUES:
                if issue.key == key:
                    return _issue(issue, with_comments=True)
            raise IntegrationError(f"GET /issue/{key} answered HTTP 404: issue not found", 404)
        raise IntegrationError(f"Unknown operation {operation!r}")

    def investigation_reads(self, facts: IncidentFacts) -> list[Read]:
        return common.plan_investigation_reads(facts)

    def _search(self, arguments: dict[str, Any]) -> dict[str, Any]:
        plan = common.SearchPlan(arguments, self.lookback_days, self.max_results)
        scored = []
        for issue in ISSUES:
            if issue.key.split("-")[0] not in self.projects:
                continue
            created = datetime.fromisoformat(issue.created)
            if not plan.since <= created <= plan.until:
                continue
            words = _words(issue)
            score = len(set(plan.words) & words)
            if set(plan.required) & words:
                scored.append((-score, -created.timestamp(), issue))
        scored.sort(key=lambda item: (item[0], item[1]))
        issues = [_issue(issue) for _, _, issue in scored[: plan.max_results]]
        return {"search": plan.describe(self.projects), "issues": issues}
