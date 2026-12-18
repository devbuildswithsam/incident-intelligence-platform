"""The real Grafana adapter (OPS-79): Grafana's HTTP API with a service
account token (a *Viewer* is enough), sent as a Bearer header.

- `query_metrics`: reads the panels of GRAFANA_DASHBOARD_UID, puts the
  service into the dashboard variable GRAFANA_SERVICE_VARIABLE (`$service`),
  and runs the panels' queries for the window through `POST /api/ds/query`
  (a read, even though it is a POST). Each series comes back summarized.
- `annotations`: `GET /api/annotations` in the window, kept when a tag or the
  text names the service (deployments, changes).
- `alerts`: alert state changes in the window (Grafana keeps them as alert
  annotations), kept when their labels name the service.
- `firing_alerts` (not a read operation): the firing alerts, for the
  polling trigger (OPS-80).

The service's name in Grafana is GRAFANA_SERVICE_ALIASES[affected system] if
set, else the affected system as a slug ("Payment gateway" ->
"payment-gateway").
"""

import copy
import json
from typing import Any
from urllib.parse import quote, urlparse

from app.core.config import Settings
from app.integrations.adapters.base import IncidentFacts, Read
from app.integrations.adapters.grafana import common
from app.integrations.http import IntegrationError, Transport, request_json

SQL_SOURCES = ("postgres", "mysql", "mssql")


def _fill(value: Any, variable: str, replacement: str) -> Any:
    """Put the service into `$service`, `${service}` and `[[service]]` in every string."""
    if isinstance(value, str):
        for pattern in (f"${{{variable}}}", f"[[{variable}]]", f"${variable}"):
            value = value.replace(pattern, replacement)
        return value
    if isinstance(value, list):
        return [_fill(item, variable, replacement) for item in value]
    if isinstance(value, dict):
        return {key: _fill(item, variable, replacement) for key, item in value.items()}
    return value


class GrafanaAdapter:
    name = "grafana"
    mode = "real"
    operations = common.OPERATIONS

    def __init__(self, settings: Settings, transport: Transport) -> None:
        assert settings.grafana_url and settings.grafana_token
        self.base = settings.grafana_url.rstrip("/")
        self.host = urlparse(self.base).netloc
        self.headers = {"Authorization": f"Bearer {settings.grafana_token.get_secret_value()}"}
        self.dashboard_uid = settings.grafana_dashboard_uid
        self.variable = settings.grafana_service_variable
        self.aliases = {
            key.strip().lower(): value for key, value in settings.grafana_service_aliases.items()
        }
        self.timeout = settings.integration_timeout_seconds
        self.transport = transport
        self._dashboard: dict[str, Any] | None = None

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return request_json(
            self.transport,
            "GET",
            f"{self.base}/api{path}",
            headers=self.headers,
            params=params,
            timeout=self.timeout,
        )

    def _query(self, body: dict[str, Any]) -> Any:
        return request_json(
            self.transport,
            "POST",
            f"{self.base}/api/ds/query",
            headers=self.headers,
            json_body=body,
            timeout=self.timeout,
        )

    def service(self, arguments: dict[str, Any]) -> str:
        name = common.service_name(arguments)
        return self.aliases.get(name.lower()) or common.slug(name)

    # --- the interface -----------------------------------------------------------------

    def check(self) -> str:
        if not self.dashboard_uid:
            self._get("/org")
            return f"Connected to {self.host} (no GRAFANA_DASHBOARD_UID: no metrics)"
        title = (self.dashboard().get("title") or self.dashboard_uid)[:80]
        return f"Connected to {self.host}; dashboard “{title}”"

    def read(self, operation: str, arguments: dict[str, Any]) -> Any:
        if operation == "query_metrics":
            return self.query_metrics(arguments)
        if operation == "annotations":
            return self.annotations(arguments)
        if operation == "alerts":
            return self.alerts(arguments)
        raise IntegrationError(f"Unknown operation {operation!r}")

    def investigation_reads(self, facts: IncidentFacts) -> list[Read]:
        reads = common.plan_investigation_reads(facts)
        return reads if self.dashboard_uid else [r for r in reads if r[0] != "query_metrics"]

    # --- metrics -----------------------------------------------------------------------

    def dashboard(self) -> dict[str, Any]:
        if self._dashboard is None:
            answer = self._get(f"/dashboards/uid/{quote(str(self.dashboard_uid))}") or {}
            self._dashboard = answer.get("dashboard") or {}
        return self._dashboard

    def queries(self, service: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """The dashboard's panel queries with the service filled in, and each
        query's panel title (by refId)."""
        queries, titles = [], {}
        panels = [p for p in self.dashboard().get("panels") or [] if p.get("targets")]
        for panel in panels[: common.MAX_PANELS]:
            for target in panel["targets"]:
                if target.get("hide"):
                    continue
                source = target.get("datasource") or panel.get("datasource") or {}
                kind = str(source.get("type") or "")
                if any(name in kind for name in SQL_SOURCES):
                    replacement = "'" + service.replace("'", "''") + "'"
                else:
                    replacement = service
                query = _fill(copy.deepcopy(target), self.variable, replacement)
                ref = f"P{panel.get('id', len(queries))}{target.get('refId', 'A')}"
                query.update({"refId": ref, "datasource": source})
                queries.append(query)
                titles[ref] = str(panel.get("title") or ref)[:80]
        return queries, titles

    def query_metrics(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self.dashboard_uid:
            raise IntegrationError("GRAFANA_DASHBOARD_UID isn't set: no panels to read.")
        service = self.service(arguments)
        around, start, end = common.window(arguments, "minutes_before", "minutes_after")
        queries, titles = self.queries(service)
        if not queries:
            raise IntegrationError(f"Dashboard {self.dashboard_uid} has no panel queries.")
        answer = self._query(
            {"queries": queries, "from": str(common.to_ms(start)), "to": str(common.to_ms(end))}
        )
        panels = []
        for ref, result in ((answer or {}).get("results") or {}).items():
            entry: dict[str, Any] = {"panel": titles.get(ref, ref)}
            if result.get("error"):
                entry["error"] = common.excerpt(str(result["error"]))
            else:
                entry["series"] = self._series(result.get("frames") or [])
            panels.append(entry)
        return {
            "service": service,
            "dashboard": self.dashboard_uid,
            "from": common.iso(start),
            "to": common.iso(end),
            "around": common.iso(around),
            "panels": panels,
        }

    @staticmethod
    def _series(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
        series = []
        for frame in frames:
            fields = (frame.get("schema") or {}).get("fields") or []
            values = (frame.get("data") or {}).get("values") or []
            times_at = next((i for i, f in enumerate(fields) if f.get("type") == "time"), None)
            if times_at is None or times_at >= len(values):
                continue
            times = [common.from_ms(t) for t in values[times_at]]
            for index, field in enumerate(fields):
                if field.get("type") != "number" or index >= len(values):
                    continue
                labels = field.get("labels") or {}
                name = field.get("config", {}).get("displayNameFromDS") or field.get("name", "")
                if labels:
                    name += " " + json.dumps(labels, sort_keys=True)
                series.append(common.summarize(str(name)[:100], times, values[index]))
        return series[: common.MAX_SERIES]

    # --- firing alerts, for polling (OPS-80) ------------------------------------------

    def firing_alerts(self) -> Any:
        """Grafana's firing alerts (its built-in Alertmanager's list)."""
        return self._get(
            "/alertmanager/grafana/api/v2/alerts",
            {"active": "true", "silenced": "false", "inhibited": "false"},
        )

    # --- annotations and alerts --------------------------------------------------------

    def _annotations(self, kind: str, start: Any, end: Any, limit: int) -> list[dict[str, Any]]:
        answer = self._get(
            "/annotations",
            {"type": kind, "from": common.to_ms(start), "to": common.to_ms(end), "limit": limit},
        )
        return [a for a in answer or [] if isinstance(a, dict)]

    def annotations(self, arguments: dict[str, Any]) -> dict[str, Any]:
        service = self.service(arguments)
        around, start, end = common.window(arguments, "hours_before", "hours_after")
        found = []
        for item in self._annotations("annotation", start, end, 200):
            tags = [str(tag) for tag in item.get("tags") or []]
            text = str(item.get("text") or "")
            if service in tags or service in text.lower():
                found.append(
                    {
                        "time": common.iso(common.from_ms(item.get("time", 0))),
                        "tags": tags[:6],
                        "text": common.excerpt(text),
                    }
                )
        found.sort(key=lambda a: a["time"])
        return {
            "service": service,
            "from": common.iso(start),
            "to": common.iso(end),
            "annotations": found[-common.MAX_ANNOTATIONS :],
        }

    def alerts(self, arguments: dict[str, Any]) -> dict[str, Any]:
        service = self.service(arguments)
        around, start, end = common.window(arguments, "hours_before", "hours_after")
        changes = []
        for item in self._annotations("alert", start, end, 500):
            text = str(item.get("text") or "")
            if f"service={service}" not in text and service not in text.lower():
                continue
            values = (item.get("data") or {}).get("values") or {}
            changes.append(
                {
                    "time": common.iso(common.from_ms(item.get("time", 0))),
                    "alert": common.excerpt(str(item.get("alertName") or ""), 80),
                    "state": item.get("newState"),
                    "previous": item.get("prevState"),
                    "values": {k: v for k, v in values.items() if isinstance(v, int | float)},
                }
            )
        changes.sort(key=lambda a: a["time"])
        return {
            "service": service,
            "from": common.iso(start),
            "to": common.iso(end),
            "changes": changes[-common.MAX_ALERTS :],
        }
