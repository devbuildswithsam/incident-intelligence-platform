"""The real Jira Cloud adapter (OPS-76), REST API v3.

- Authentication: the account's email and an API token, as HTTP Basic auth
  in a header (never in the URL, never logged).
- `search_issues` builds the JQL itself, from checked keywords only:
  `project in (<JIRA_PROJECTS>) AND created >= … AND created <= … AND
  (text ~ "system word" OR …) ORDER BY created DESC` (the text's words only
  when no system is given), sent to `POST /search/jql`.
- `get_issue` reads one issue of a configured project, with its latest
  comments (their text only: no authors).

Answers keep only the fields Incident Intelligence needs. They are redacted and recorded
by `IntegrationService`, like every external answer.
"""

import base64
from typing import Any
from urllib.parse import quote, urlparse

from app.core.config import Settings
from app.integrations.adapters.base import IncidentFacts, Read
from app.integrations.adapters.jira import common
from app.integrations.http import IntegrationError, Transport, request_json

FIELDS = [
    "summary",
    "issuetype",
    "status",
    "resolution",
    "created",
    "resolutiondate",
    "labels",
    "components",
    "description",
]


def _name(value: Any) -> str | None:
    return value.get("name") if isinstance(value, dict) else None


class JiraCloudAdapter:
    name = "jira"
    mode = "real"
    operations = common.OPERATIONS

    def __init__(self, settings: Settings, transport: Transport) -> None:
        assert settings.jira_url and settings.jira_email and settings.jira_api_token
        self.base = settings.jira_url.rstrip("/")
        self.host = urlparse(self.base).netloc
        token = settings.jira_api_token.get_secret_value()
        basic = base64.b64encode(f"{settings.jira_email}:{token}".encode()).decode("ascii")
        self.headers = {"Authorization": f"Basic {basic}"}
        self.projects = list(settings.jira_projects)
        self.lookback_days = settings.jira_lookback_days
        self.max_results = settings.jira_max_results
        self.timeout = settings.integration_timeout_seconds
        self.transport = transport

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        return request_json(
            self.transport,
            method,
            f"{self.base}/rest/api/3{path}",
            headers=self.headers,
            timeout=self.timeout,
            **kwargs,
        )

    def check(self) -> str:
        self._call("GET", "/myself")  # who we are isn't shown: it may be a person's name
        found = []
        for key in self.projects:
            try:
                self._call("GET", f"/project/{quote(key)}")
                found.append(key)
            except IntegrationError as error:
                if error.status not in (403, 404):
                    raise
        missing = [key for key in self.projects if key not in found]
        if missing:
            raise IntegrationError(
                f"Signed in to {self.host}, but can't see project(s) {', '.join(missing)}."
            )
        return f"Signed in to {self.host}; projects {', '.join(found)}"

    def read(self, operation: str, arguments: dict[str, Any]) -> Any:
        if operation == "search_issues":
            return self._search(arguments)
        if operation == "get_issue":
            key = common.check_key(arguments, self.projects)
            answer = self._call(
                "GET", f"/issue/{quote(key)}", params={"fields": ",".join([*FIELDS, "comment"])}
            )
            return self._issue(answer, with_comments=True)
        raise IntegrationError(f"Unknown operation {operation!r}")

    def investigation_reads(self, facts: IncidentFacts) -> list[Read]:
        return common.plan_investigation_reads(facts)

    def jql(self, plan: common.SearchPlan) -> str:
        projects = ", ".join(f'"{key}"' for key in self.projects)
        words = " OR ".join(f'text ~ "{word}"' for word in plan.required)
        return (
            f"project in ({projects}) "
            f'AND created >= "{plan.since:%Y-%m-%d}" AND created <= "{plan.until:%Y-%m-%d %H:%M}" '
            f"AND ({words}) ORDER BY created DESC"
        )

    def _search(self, arguments: dict[str, Any]) -> dict[str, Any]:
        plan = common.SearchPlan(arguments, self.lookback_days, self.max_results)
        answer = self._call(
            "POST",
            "/search/jql",
            json_body={"jql": self.jql(plan), "maxResults": plan.max_results, "fields": FIELDS},
        )
        raw = (answer or {}).get("issues") or []
        issues = [self._issue(item) for item in raw[: plan.max_results]]
        return {"search": plan.describe(self.projects), "issues": issues}

    def _issue(self, item: Any, *, with_comments: bool = False) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise IntegrationError("Jira answered an issue in an unexpected shape.")
        fields = item.get("fields") or {}
        key = str(item.get("key", ""))
        project = key.split("-")[0]
        if project not in self.projects:  # never pass on anything outside the scope
            raise IntegrationError(
                f"Jira answered an issue outside the configured projects ({key})."
            )
        shaped: dict[str, Any] = {
            "key": key,
            "summary": common.excerpt(str(fields.get("summary") or ""), 200),
            "type": _name(fields.get("issuetype")),
            "status": _name(fields.get("status")),
            "resolution": _name(fields.get("resolution")),
            "created": fields.get("created"),
            "resolved": fields.get("resolutiondate"),
            "labels": [str(label) for label in fields.get("labels") or []][:10],
            "components": [c for c in (_name(c) for c in fields.get("components") or []) if c],
            "description": common.excerpt(
                common.adf_text(fields.get("description")),
                common.EXCERPT_CHARS if with_comments else common.SEARCH_EXCERPT_CHARS,
            ),
            "url": f"{self.base}/browse/{quote(key)}",
        }
        if with_comments:
            comments = ((fields.get("comment") or {}).get("comments") or [])[-3:]
            shaped["comments"] = [
                common.excerpt(common.adf_text(c.get("body")), common.COMMENT_CHARS)
                for c in comments
                if isinstance(c, dict)
            ]
        return shaped
