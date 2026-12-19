"""The mock external monitoring MCP server (OPS-69).

No database: the server has its own synthetic data. The tests use it the way
Incident Intelligence's MCP client will (OPS-70), through the SDK's `Client`, in-process.
"""

import ast
import json
import sys
from pathlib import Path

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp import Client, StdioServerParameters

from mock_servers.monitoring import data
from mock_servers.monitoring import server as monitoring

READ_TOOLS = ["list_services", "recent_deployments", "service_metrics", "open_alerts"]
SCENARIOS = Path(__file__).resolve().parents[2] / "evaluation" / "scenarios"
SAMPLE_INCIDENTS = Path(__file__).resolve().parents[2] / "sample_data" / "incidents"


@pytest.fixture(autouse=True)
def fresh_acknowledgements():
    monitoring.acknowledgements.clear()
    yield
    monitoring.acknowledgements.clear()


def call(tool: str, arguments: dict | None = None):
    """(is_error, structured result or error text)"""

    async def run():
        async with Client(monitoring.server) as client:
            result = await client.call_tool(tool, arguments or {})
            if result.is_error:
                return True, result.content[0].text
            return False, result.structured_content

    return anyio.run(run)


def tools():
    async def run():
        async with Client(monitoring.server) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    return anyio.run(run)


def test_four_read_tools_and_one_write_tool():
    found = tools()

    assert list(found) == [*READ_TOOLS, "acknowledge_alert"]
    for name in READ_TOOLS:
        assert found[name].annotations.read_only_hint is True, name
    write = found["acknowledge_alert"].annotations
    assert write.read_only_hint is False and write.destructive_hint is False
    assert all(tool.description for tool in found.values())


def test_every_affected_system_is_a_known_service():
    """OPS-71 looks services up by the incident's affected system."""
    systems = {
        json.loads((folder / "incident.json").read_text(encoding="utf-8"))["affected_system"]
        for folder in SCENARIOS.iterdir()
        if (folder / "incident.json").exists()
    }
    incidents = json.loads((SAMPLE_INCIDENTS / "incidents.json").read_text(encoding="utf-8"))
    rows = incidents if isinstance(incidents, list) else incidents["incidents"]
    systems |= {row["affected_system"] for row in rows}

    for system in sorted(systems):
        assert monitoring.find_service(system), system
    assert monitoring.find_service("  POS-APP ").name == "pos-app"


def test_unknown_service():
    error, message = call("recent_deployments", {"service": "toaster"})
    assert error and "Unknown service 'toaster'" in message and "pos-app" in message


def test_the_bad_release_shows_up_before_the_incident():
    """Scenario 10: release 3.8.0 at 12:10, errors from 12:11."""
    error, result = call(
        "recent_deployments",
        {"service": "Mobile checkout API", "around": "2026-11-26T12:15:00Z", "hours": 24},
    )

    assert not error, result
    [deployment] = result["deployments"]
    assert (deployment["version"], deployment["previous_version"]) == ("3.8.0", "3.7.4")
    assert deployment["time"] == "2026-11-26T12:10:00Z"
    # A week later, with a 24-hour window, it's out of view.
    later = call("recent_deployments", {"service": "mobile-checkout-api", "around": "2026-12-03"})
    assert later[1]["deployments"] == []


def test_metrics_around_an_incident():
    error, result = call(
        "service_metrics",
        {"service": "pos-app", "around": "2026-11-28T10:02:00Z", "minutes_before": 30},
    )

    assert not error, result
    latency = result["metrics"]["latency_p95_ms"]
    assert latency["unusual"] is True and latency["max"] == 14000
    assert latency["points"][0] == ["2026-11-28T09:32:00Z", latency["points"][0][1]]
    assert latency["points"][0][1] < 500  # normal before the incident
    assert result["metrics"]["memory_percent"]["unusual"] is False
    assert len(latency["points"]) == 13  # 09:32 … 10:32, every 5 minutes
    assert latency["unusual_from"] == "2026-11-28T10:02:00Z"
    assert result["metrics"]["memory_percent"]["unusual_from"] is None


def test_metrics_summary_only():
    error, result = call(
        "service_metrics",
        {"service": "pos-app", "around": "2026-11-28T10:02:00Z", "points": False},
    )
    assert not error
    assert "points" not in result["metrics"]["latency_p95_ms"]
    assert len(str(result)) < 1200  # small enough for an investigation's evidence


def test_a_quiet_service_has_nothing_unusual():
    error, result = call(
        "service_metrics", {"service": "notification-service", "around": "2026-11-10T10:00:00Z"}
    )
    assert not error
    assert not any(metric["unusual"] for metric in result["metrics"].values())


def test_long_windows_are_capped():
    error, result = call(
        "service_metrics",
        {"service": "pos-app", "minutes_before": 720, "minutes_after": 720, "step_minutes": 1},
    )
    assert not error
    assert len(result["metrics"]["cpu_percent"]["points"]) <= monitoring.MAX_POINTS + 1


def test_metric_values_are_repeatable():
    service = monitoring.find_service("payment-gateway")
    when = data.t("2026-10-24 19:30")
    assert data.metric_value(service, "latency_p95_ms", when) == 9000
    assert data.metric_value(service, "latency_p95_ms", when) == 9000


def test_alerts_firing_at_a_moment():
    error, result = call("open_alerts", {"around": "2026-11-28T10:30:00Z"})

    assert not error
    assert [alert["id"] for alert in result["alerts"]] == ["ALR-2008", "ALR-2009"]
    assert result["alerts"][0]["severity"] == "critical"
    assert all(alert["firing"] and not alert["acknowledged"] for alert in result["alerts"])
    only = call("open_alerts", {"service": "payment-gateway", "around": "2026-11-28T10:30:00Z"})
    assert [alert["id"] for alert in only[1]["alerts"]] == ["ALR-2009"]


def test_acknowledge_an_alert():
    error, alert = call("acknowledge_alert", {"alert_id": "alr-2012", "note": "Looking at it"})

    assert not error, alert
    assert alert["acknowledged"] and alert["acknowledgement"]["note"] == "Looking at it"
    assert alert["acknowledgement"]["by"] == "incident-intelligence"
    # Twice changes nothing; the first acknowledgement stays.
    again = call(
        "acknowledge_alert", {"alert_id": "ALR-2012", "note": "Second", "acknowledged_by": "x"}
    )
    assert again[1]["acknowledgement"]["note"] == "Looking at it"
    listed = call("open_alerts", {"service": "order-api"})[1]["alerts"]
    assert {a["id"]: a["acknowledged"] for a in listed} == {"ALR-2012": True, "ALR-2013": False}


def test_acknowledge_errors():
    assert "not found" in call("acknowledge_alert", {"alert_id": "ALR-1", "note": "x"})[1]
    error, message = call("acknowledge_alert", {"alert_id": "ALR-2001", "note": "x"})
    assert error and "already resolved" in message
    error, message = call("acknowledge_alert", {"alert_id": "ALR-2012", "note": ""})
    assert error  # a note is required


def test_it_is_not_part_of_incident_intelligence():
    """An external server: it must never import Incident Intelligence's code."""
    folder = Path(monitoring.__file__).parent
    for path in folder.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not any(name == "app" or name.startswith("app.") for name in names), path


def test_http_rejects_other_hosts(monkeypatch):
    monkeypatch.setenv("MONITORING_MCP_ALLOWED_HOSTS", "mcp-monitoring:*")
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    headers = {"accept": "application/json, text/event-stream"}
    with TestClient(monitoring.http_app()) as http:
        bad = http.post("/mcp", json=ping, headers={**headers, "host": "evil.example"})
        good = http.post("/mcp", json=ping, headers={**headers, "host": "mcp-monitoring:8002"})
    assert bad.status_code == 421
    assert good.status_code == 200


def test_the_stdio_entry_point_starts():
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "mock_servers.monitoring.server"]
    )

    async def run():
        async with Client(params) as client:
            return [tool.name for tool in (await client.list_tools()).tools]

    assert anyio.run(run) == [*READ_TOOLS, "acknowledge_alert"]
