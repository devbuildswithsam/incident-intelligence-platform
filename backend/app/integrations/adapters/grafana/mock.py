"""The mock Grafana adapter (OPS-79): no Grafana, no network.

It answers from the fictional monitoring world that the mock monitoring MCP
server (OPS-69) and the local Grafana demo (OPS-78) also use: the same
services, anomalies, deployments and alerts. One source of truth keeps the
three consistent with the sample incidents. The answers have the same shape
as the real adapter's.
"""

from datetime import datetime
from typing import Any

from app.core.config import Settings
from app.integrations.adapters.base import IncidentFacts, Read
from app.integrations.adapters.grafana import common
from app.integrations.http import IntegrationError, Transport

PANELS = (
    ("Error rate", "error_rate_percent"),
    ("Latency p95", "latency_p95_ms"),
    ("CPU", "cpu_percent"),
    ("Requests per minute", "requests_per_min"),
)


def _world():
    # Imported here: the fictional dataset lives with the mock servers.
    from mock_servers.monitoring import data

    return data


class MockGrafanaAdapter:
    name = "grafana"
    mode = "mock"
    operations = common.OPERATIONS

    def __init__(self, settings: Settings, transport: Transport | None = None) -> None:
        self.aliases = {k.strip().lower(): v for k, v in settings.grafana_service_aliases.items()}

    def check(self) -> str:
        return f"Mock Grafana: {len(_world().SERVICES)} fictional services"

    def investigation_reads(self, facts: IncidentFacts) -> list[Read]:
        return common.plan_investigation_reads(facts)

    def read(self, operation: str, arguments: dict[str, Any]) -> Any:
        service = self._find(common.service_name(arguments))
        if operation == "query_metrics":
            return self._metrics(service, arguments)
        if operation == "annotations":
            return self._annotations(service, arguments)
        if operation == "alerts":
            return self._alerts(service, arguments)
        raise IntegrationError(f"Unknown operation {operation!r}")

    def _find(self, name: str):
        data = _world()
        wanted = self.aliases.get(name.lower(), name).lower()
        for service in data.SERVICES:
            names = (service.name, service.display_name, *service.aliases)
            if wanted in (candidate.lower() for candidate in names) or wanted == service.name:
                return service
        if common.slug(wanted) in {s.name for s in data.SERVICES}:
            return next(s for s in data.SERVICES if s.name == common.slug(wanted))
        raise IntegrationError(f"No service {name!r} in Grafana (mock).")

    def _metrics(self, service, arguments: dict[str, Any]) -> dict[str, Any]:
        data = _world()
        around, start, end = common.window(arguments, "minutes_before", "minutes_after")
        # 61 evenly spaced points over the window (one if the window is empty).
        delta = (end - start) / 60
        times: list[datetime] = [start + delta * i for i in range(61)] if end > start else [start]
        panels = [
            {
                "panel": title,
                "series": [
                    common.summarize(
                        service.name, times, [data.metric_value(service, metric, t) for t in times]
                    )
                ],
            }
            for title, metric in PANELS
        ]
        return {
            "service": service.name,
            "dashboard": "mock",
            "from": common.iso(start),
            "to": common.iso(end),
            "around": common.iso(around),
            "panels": panels,
        }

    def _annotations(self, service, arguments: dict[str, Any]) -> dict[str, Any]:
        data = _world()
        around, start, end = common.window(arguments, "hours_before", "hours_after")
        found = [
            {
                "time": common.iso(d.time),
                "tags": ["deployment", d.service],
                "text": common.excerpt(
                    f"{d.id}: {d.service} {d.previous_version} → {d.version}. {d.change}"
                ),
            }
            for d in sorted(data.DEPLOYMENTS, key=lambda d: d.time)
            if d.service == service.name and start <= d.time <= end
        ]
        return {
            "service": service.name,
            "from": common.iso(start),
            "to": common.iso(end),
            "annotations": found[-common.MAX_ANNOTATIONS :],
        }

    def _alerts(self, service, arguments: dict[str, Any]) -> dict[str, Any]:
        data = _world()
        around, start, end = common.window(arguments, "hours_before", "hours_after")
        changes = []
        for alert in data.ALERTS:
            if alert.service != service.name:
                continue
            events = [(alert.fired_at, "Alerting", "Normal")]
            if alert.resolved_at:
                events.append((alert.resolved_at, "Normal", "Alerting"))
            for moment, state, previous in events:
                if start <= moment <= end:
                    changes.append(
                        {
                            "time": common.iso(moment),
                            "alert": common.excerpt(f"{alert.id} {alert.title}", 80),
                            "state": state,
                            "previous": previous,
                            "severity": alert.severity,
                        }
                    )
        changes.sort(key=lambda c: c["time"])
        return {
            "service": service.name,
            "from": common.iso(start),
            "to": common.iso(end),
            "changes": changes[-common.MAX_ALERTS :],
        }
