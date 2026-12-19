"""A mock *external* monitoring system, as an MCP server (OPS-69, ADR 0015).

Incident Intelligence's MCP client (OPS-70) needs a third-party server to talk to. This
one pretends to be a company's monitoring tool: deployments, metrics and
alerts for the fictional systems in Incident Intelligence's sample incidents. All data is
synthetic (`data.py`) and the server keeps nothing between restarts.

It is deliberately **not part of Incident Intelligence**: it never imports `app`, has its
own settings (environment variables below) and would work with any MCP
client. Four read tools and one write tool (`acknowledge_alert`), so the
client's permission rules (read allowlist, writes only via an approved
action) have something real to protect.

Run it (from backend/):

    uv run python -m mock_servers.monitoring.server           # stdio
    uv run python -m mock_servers.monitoring.server --http    # http://127.0.0.1:8002/mcp

Environment: MONITORING_MCP_HOST (127.0.0.1), MONITORING_MCP_PORT (8002),
MONITORING_MCP_ALLOWED_HOSTS (extra Host headers, comma-separated, e.g.
"mcp-monitoring:*" in Docker).
"""

import argparse
import os
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

from mock_servers.monitoring.data import ALERTS, DEPLOYMENTS, SERVICES, Service, metric_value

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
# Changes state (an alert's acknowledgement) but destroys nothing, and doing
# it twice changes nothing more.
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)

METRICS = [
    "cpu_percent",
    "memory_percent",
    "error_rate_percent",
    "latency_p95_ms",
    "requests_per_min",
]
MAX_POINTS = 60

server = MCPServer(
    "acme-monitoring",
    title="Acme Monitoring (mock, fictional data)",
    instructions=(
        "A fictional company's monitoring system: services, deployments, metrics and "
        "alerts. Times are UTC. Pass `around` (an ISO time, such as an incident's start) "
        "to look at the past; without it, tools look at the present."
    ),
    version="1.0.0",
)

# Acknowledgements made through acknowledge_alert, by alert ID (memory only).
acknowledgements: dict[str, dict[str, Any]] = {}


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _time(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


def find_service(name: str) -> Service:
    """By ID, display name or alias, ignoring case (an incident's affected
    system works as a name)."""
    wanted = name.strip().lower()
    for service in SERVICES:
        names = (service.name, service.display_name, *service.aliases)
        if wanted in (candidate.lower() for candidate in names):
            return service
    known = ", ".join(service.name for service in SERVICES)
    raise ToolError(f"Unknown service {name!r}. Known services: {known}")


def _alert(alert, around: datetime) -> dict[str, Any]:
    ack = acknowledgements.get(alert.id)
    return {
        "id": alert.id,
        "service": alert.service,
        "severity": alert.severity,
        "title": alert.title,
        "fired_at": _time(alert.fired_at),
        "resolved_at": _time(alert.resolved_at),
        "firing": alert.fired_at <= around
        and (alert.resolved_at is None or alert.resolved_at > around),
        "acknowledged": ack is not None,
        "acknowledgement": ack,
    }


ServiceName = Annotated[
    str,
    Field(description="A service ID such as pos-app, or its name such as 'Retail POS application'"),
]
Around = Annotated[
    datetime | None,
    Field(
        description="Look at this moment (ISO 8601, UTC), e.g. an incident's start. Default: now"
    ),
]


@server.tool(annotations=READ)
def list_services() -> dict[str, Any]:
    """Every monitored service with its ID, display name and owning team."""
    return {
        "services": [
            {"id": service.name, "name": service.display_name, "team": service.team}
            for service in SERVICES
        ]
    }


@server.tool(annotations=READ)
def recent_deployments(
    service: ServiceName,
    around: Around = None,
    hours: Annotated[int, Field(ge=1, le=336, description="How far back to look")] = 48,
) -> dict[str, Any]:
    """Deployments and configuration changes of a service in the `hours` before
    `around` (and the hour after it), newest first."""
    found = find_service(service)
    moment = _utc(around)
    start, end = moment - timedelta(hours=hours), moment + timedelta(hours=1)
    deployments = sorted(
        (d for d in DEPLOYMENTS if d.service == found.name and start <= d.time <= end),
        key=lambda d: d.time,
        reverse=True,
    )
    return {
        "service": found.name,
        "window": {"from": _time(start), "to": _time(end)},
        "deployments": [
            {
                "id": d.id,
                "version": d.version,
                "previous_version": d.previous_version,
                "time": _time(d.time),
                "author": d.author,
                "change": d.change,
            }
            for d in deployments
        ],
    }


@server.tool(annotations=READ)
def service_metrics(
    service: ServiceName,
    around: Around = None,
    minutes_before: Annotated[int, Field(ge=5, le=720)] = 60,
    minutes_after: Annotated[int, Field(ge=0, le=720)] = 30,
    step_minutes: Annotated[int, Field(ge=1, le=60)] = 5,
    points: Annotated[bool, Field(description="Include every point (false: summary only)")] = True,
) -> dict[str, Any]:
    """CPU, memory, error rate, p95 latency and request rate of a service around
    a moment. Each metric has its normal value, its range in the window,
    whether it moved far from normal (`unusual`) and when it first did, plus
    the points (unless points=false)."""
    found = find_service(service)
    moment = _utc(around).replace(second=0, microsecond=0)
    start = moment - timedelta(minutes=minutes_before)
    end = moment + timedelta(minutes=minutes_after)
    step = timedelta(minutes=max(step_minutes, (minutes_before + minutes_after) // MAX_POINTS, 1))
    times = []
    when = start
    while when <= end:
        times.append(when)
        when += step
    metrics = {}
    for metric in METRICS:
        values = [metric_value(found, metric, when) for when in times]
        usual = found.normal[metric]
        limit = max(usual * 0.5, 1.0)
        first = next(
            (when for when, value in zip(times, values, strict=True) if abs(value - usual) > limit),
            None,
        )
        metrics[metric] = {
            "normal": usual,
            "min": min(values),
            "max": max(values),
            "unusual": first is not None,
            "unusual_from": _time(first),
        }
        if points:
            metrics[metric]["points"] = [
                [_time(when), value] for when, value in zip(times, values, strict=True)
            ]
    return {
        "service": found.name,
        "window": {"from": _time(start), "to": _time(end), "step_minutes": step.seconds // 60},
        "metrics": metrics,
    }


@server.tool(annotations=READ)
def open_alerts(
    service: Annotated[str | None, Field(description="Only this service (default: all)")] = None,
    around: Around = None,
) -> dict[str, Any]:
    """Alerts that were firing at `around` (default: now), most severe first."""
    moment = _utc(around)
    name = find_service(service).name if service else None
    rank = {"critical": 0, "warning": 1, "info": 2}
    alerts = [
        _alert(alert, moment)
        for alert in ALERTS
        if (name is None or alert.service == name)
        and alert.fired_at <= moment
        and (alert.resolved_at is None or alert.resolved_at > moment)
    ]
    alerts.sort(key=lambda alert: (rank[alert["severity"]], alert["fired_at"]))
    return {"at": _time(moment), "alerts": alerts}


@server.tool(annotations=WRITE)
def acknowledge_alert(
    alert_id: Annotated[str, Field(description="The alert's ID, such as ALR-2008")],
    note: Annotated[str, Field(min_length=1, max_length=500, description="Why, for the on-call")],
    acknowledged_by: Annotated[str, Field(min_length=1, max_length=100)] = "incident-intelligence",
) -> dict[str, Any]:
    """Acknowledge an open alert so the on-call knows someone is on it. A WRITE:
    it changes the alert for everyone who uses this monitoring system."""
    alert = next((alert for alert in ALERTS if alert.id == alert_id.strip().upper()), None)
    if alert is None:
        raise ToolError(f"Alert {alert_id} not found")
    if alert.resolved_at is not None:
        raise ToolError(f"Alert {alert.id} is already resolved")
    acknowledgements.setdefault(
        alert.id,
        {"by": acknowledged_by, "at": _time(datetime.now(UTC)), "note": note},
    )
    return _alert(alert, datetime.now(UTC))


def _extra_hosts(value: str) -> list[str]:
    return [host.strip() for host in value.split(",") if host.strip()]


def http_app():
    """The streamable HTTP app, with DNS-rebinding protection (as Incident Intelligence's)."""
    return server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        host=os.environ.get("MONITORING_MCP_HOST", "127.0.0.1"),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[
                "127.0.0.1:*",
                "localhost:*",
                *_extra_hosts(os.environ.get("MONITORING_MCP_ALLOWED_HOSTS", "")),
            ],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP, not stdio")
    args = parser.parse_args()
    if not args.http:
        server.run()
        return
    import uvicorn

    uvicorn.run(
        http_app(),
        host=os.environ.get("MONITORING_MCP_HOST", "127.0.0.1"),
        port=int(os.environ.get("MONITORING_MCP_PORT", "8002")),
    )


if __name__ == "__main__":
    main()
