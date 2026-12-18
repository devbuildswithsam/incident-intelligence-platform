"""What the mock and the real Jira adapter share (OPS-76): the operations,
how their arguments are checked, and the shape of an issue in an answer.

Searches are always limited, whatever the arguments say:
- to the configured projects (JIRA_PROJECTS; the mock's own project if empty);
- to a time window: JIRA_LOOKBACK_DAYS before `until` (the incident's start);
- to keywords from the affected system and the title. There is no raw JQL
  argument, so a caller can't widen the search.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.integrations.adapters.base import IncidentFacts, Operation, Read
from app.integrations.http import IntegrationError

OPERATIONS = (
    Operation(
        "search_issues",
        "Past issues in the configured projects matching the affected system and "
        "keywords, before the incident",
    ),
    Operation("get_issue", "One issue in the configured projects, with its latest comments"),
)

ISSUE_KEY = re.compile(r"^([A-Z][A-Z0-9_]{1,9})-[1-9][0-9]{0,8}$")
WORD = re.compile(r"[a-z0-9][a-z0-9-]{1,40}")
MAX_KEYWORDS = 8
EXCERPT_CHARS = 400  # get_issue
SEARCH_EXCERPT_CHARS = 200  # each search result: several fit the evidence budget
COMMENT_CHARS = 300

# Words that match almost everything in an IT backlog.
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "the",
        "to",
        "was",
        "were",
        "with",
        "after",
        "before",
        "during",
        "not",
        "no",
        "can",
        "cannot",
        "could",
        "did",
        "does",
        "into",
        "over",
        "under",
        "via",
        "when",
        "while",
        "application",
        "app",
        "service",
        "services",
        "system",
        "systems",
        "error",
        "errors",
        "failing",
        "failed",
        "failure",
        "fails",
        "issue",
        "issues",
        "incident",
        "problem",
        "problems",
        "down",
        "slow",
        "some",
        "all",
        "users",
        "user",
        "api",
    ]
)


def keywords(*texts: str) -> list[str]:
    """Distinct, lower-case search words (letters, digits and dashes only, so
    they are safe inside a JQL string)."""
    seen: list[str] = []
    for text in texts:
        for word in WORD.findall((text or "").lower()):
            if word not in STOPWORDS and word not in seen and not word.isdigit():
                seen.append(word)
    return seen[:MAX_KEYWORDS]


def parse_time(value: Any, name: str) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as error:
        raise IntegrationError(
            f"{name} must be an ISO date or time, e.g. 2026-11-28T10:00"
        ) from error
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class SearchPlan:
    """A checked `search_issues` request."""

    def __init__(self, arguments: dict[str, Any], lookback_days: int, max_results: int) -> None:
        system = keywords(str(arguments.get("system") or ""))
        text = keywords(str(arguments.get("text") or ""))
        # An issue must mention the system (any of its words) when one is given;
        # the text's words only rank the matches (mock) or stand in without a system.
        self.required = system or text
        self.words = keywords(" ".join(system + text))
        if not self.words:
            raise IntegrationError("search_issues needs a system or text with searchable words.")
        self.until = parse_time(arguments.get("until"), "until") or datetime.now(UTC)
        since = parse_time(arguments.get("since"), "since")
        earliest = self.until - timedelta(days=lookback_days)
        self.since = max(since, earliest) if since else earliest
        try:
            wanted = int(arguments.get("max_results") or max_results)
        except (TypeError, ValueError) as error:
            raise IntegrationError("max_results must be a number.") from error
        self.max_results = max(1, min(wanted, max_results))

    def describe(self, projects: list[str]) -> dict[str, Any]:
        return {
            "projects": projects,
            "required": self.required,
            "keywords": self.words,
            "since": self.since.date().isoformat(),
            "until": self.until.date().isoformat(),
            "max_results": self.max_results,
        }


def check_key(arguments: dict[str, Any], projects: list[str]) -> str:
    key = str(arguments.get("key") or "").strip().upper()
    match = ISSUE_KEY.match(key)
    if not match:
        raise IntegrationError("get_issue needs an issue key such as OPSDEMO-12.")
    if match.group(1) not in projects:
        raise IntegrationError(f"{key} isn't in the configured projects ({', '.join(projects)}).")
    return key


def plan_investigation_reads(facts: IncidentFacts) -> list[Read]:
    """One related-issue search per investigation: the affected system and
    the title's words, before the incident started."""
    if not keywords(facts.affected_system, facts.title):
        return []
    arguments: dict[str, Any] = {"system": facts.affected_system, "text": facts.title}
    if facts.started_at:
        # A day after the start: issues raised while it was going on count too.
        arguments["until"] = (facts.started_at + timedelta(days=1)).isoformat()
    return [("search_issues", arguments)]


def excerpt(text: str, limit: int = EXCERPT_CHARS) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def adf_text(node: Any) -> str:
    """Plain text from Atlassian Document Format (Jira Cloud's rich text)."""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return " ".join(part for part in (adf_text(child) for child in node) if part)
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return str(node.get("text", ""))
    return adf_text(node.get("content", []))
