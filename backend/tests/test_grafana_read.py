"""Grafana read (OPS-79): metrics, annotations and alerts as cited evidence.

The mock answers from the fictional monitoring world. The real adapter gets a
fake transport that answers like Grafana's HTTP API (shapes taken from the
local Grafana demo, OPS-78). No test talks to a real Grafana.
"""

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.integrations.adapters import registry
from app.integrations.adapters.base import IncidentFacts
from app.integrations.adapters.grafana import common
from app.integrations.adapters.grafana.mock import MockGrafanaAdapter
from app.integrations.adapters.grafana.real import GrafanaAdapter
from app.integrations.http import HttpRequest, HttpResponse, IntegrationError
from tests.test_investigations import LOG, start
from tests.test_log_upload import api, upload, upload_dir  # noqa: F401  (fixtures)

TOKEN = "glsa_test_token_Wx77"
START = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
FACTS = IncidentFacts(1, "Card payments timing out", "Payment gateway", START)

DASHBOARD = {
    "dashboard": {
        "uid": "incident-intelligence-demo",
        "title": "Incident Intelligence demo: services",
        "panels": [
            {
                "id": 1,
                "title": "Error rate",
                "targets": [
                    {
                        "refId": "A",
                        "datasource": {"type": "grafana-postgresql-datasource", "uid": "pg"},
                        "rawSql": "SELECT time, service AS metric, value FROM m "
                        "WHERE service IN ($service) AND $__timeFilter(time)",
                        "format": "time_series",
                    },
                    {"refId": "B", "hide": True, "rawSql": "SELECT 1"},
                ],
            },
            {
                "id": 2,
                "title": "Requests",
                "datasource": {"type": "prometheus", "uid": "prom"},
                "targets": [
                    {"refId": "A", "expr": 'rate(http_requests{service=~"${service}"}[5m])'}
                ],
            },
            {"id": 3, "type": "text", "title": "Notes"},
        ],
    }
}
T0 = int(START.timestamp() * 1000)
FRAMES = {
    "results": {
        "P1A": {
            "frames": [
                {
                    "schema": {
                        "fields": [
                            {"name": "Time", "type": "time"},
                            {"name": "payment-gateway", "type": "number"},
                        ]
                    },
                    "data": {"values": [[T0, T0 + 300_000, T0 + 600_000], [0.2, 18.0, None]]},
                }
            ]
        },
        "P2A": {"error": "datasource not found"},
    }
}
ANNOTATIONS = [
    {
        "id": 5,
        "time": T0 - 180_000,
        "tags": ["deployment", "payment-gateway"],
        "text": "DEP-3109: 2.4.0",
    },
    {"id": 6, "time": T0 - 90_000, "tags": ["deployment", "pos-app"], "text": "DEP-3110"},
]
ALERT_NOTES = [
    {
        "id": 9,
        "time": T0 + 60_000,
        "alertName": "High error rate",
        "newState": "Alerting",
        "prevState": "Pending",
        "text": "High error rate {alertname=High error rate, service=payment-gateway} - A=21.6",
        "data": {"values": {"A": 21.6, "C": 1}},
    },
    {
        "id": 10,
        "time": T0 + 60_000,
        "alertName": "High error rate",
        "newState": "Alerting",
        "text": "High error rate {service=pos-app}",
    },
]


class FakeGrafana:
    def __init__(self) -> None:
        self.sent: list[HttpRequest] = []

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.sent.append(request)
        url = urlparse(request.url)
        query = parse_qs(url.query)
        if url.path == "/api/dashboards/uid/incident-intelligence-demo":
            body: object = DASHBOARD
        elif url.path == "/api/ds/query":
            body = FRAMES
        elif url.path == "/api/annotations":
            body = ALERT_NOTES if query["type"] == ["alert"] else ANNOTATIONS
        elif url.path == "/api/org":
            body = {"id": 1}
        else:
            return HttpResponse(404, b'{"message": "Not found"}')
        return HttpResponse(200, json.dumps(body).encode())


def real_settings(**extra) -> Settings:
    values = {
        "grafana_adapter": "real",
        "grafana_url": "http://grafana.example:3000/",
        "grafana_token": SecretStr(TOKEN),
        "grafana_dashboard_uid": "incident-intelligence-demo",
    }
    return Settings(_env_file=None, **{**values, **extra})


# --- shared rules -------------------------------------------------------------------


def test_windows_have_limits():
    around, start, end = common.window(
        {"around": "2026-11-28T10:00:00Z", "minutes_before": 99999, "minutes_after": -5},
        "minutes_before",
        "minutes_after",
    )
    assert (around - start).total_seconds() == 24 * 3600 and end == around
    with pytest.raises(IntegrationError, match="ISO time"):
        common.window({"around": "yesterday"}, "hours_before", "hours_after")
    assert common.slug(" Payment gateway ") == "payment-gateway"


def test_investigation_reads():
    reads = common.plan_investigation_reads(FACTS)
    assert [op for op, _ in reads] == ["query_metrics", "annotations", "alerts"]
    assert reads[0][1] == {"service": "Payment gateway", "around": "2026-11-28T10:00Z"}
    assert common.plan_investigation_reads(IncidentFacts(1, "x", "", START)) == []


# --- the mock -------------------------------------------------------------------------


def test_mock_answers_from_the_fictional_world():
    grafana = MockGrafanaAdapter(Settings(_env_file=None))
    metrics = grafana.read(
        "query_metrics", {"service": "Payment gateway", "around": "2026-11-28T10:30:00Z"}
    )
    latency = next(p for p in metrics["panels"] if p["panel"] == "Latency p95")["series"][0]
    assert latency["max"] == 11000.0 and latency["first"] < 1000
    notes = grafana.read(
        "annotations", {"service": "payment-gateway", "around": "2026-11-28T10:30:00Z"}
    )
    assert [a["text"][:8] for a in notes["annotations"]] == ["DEP-3109"]
    alerts = grafana.read(
        "alerts", {"service": "Retail POS application", "around": "2026-11-28T10:30:00Z"}
    )
    assert alerts["changes"][0]["state"] == "Alerting"
    with pytest.raises(IntegrationError, match="No service"):
        grafana.read("alerts", {"service": "Nothing like it"})


# --- the real adapter, with a fake Grafana --------------------------------------------


def test_real_metrics_fill_the_variable_and_summarize():
    fake = FakeGrafana()
    grafana = GrafanaAdapter(real_settings(), fake)

    answer = grafana.read(
        "query_metrics", {"service": "Payment gateway", "around": "2026-11-28T10:00:00Z"}
    )

    query = next(r for r in fake.sent if r.url.endswith("/api/ds/query"))
    assert query.method == "POST"
    assert query.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in query.url
    body = json.loads(query.body or b"")
    sql, prom = body["queries"]  # the hidden query is skipped, the text panel has none
    assert "IN ('payment-gateway')" in sql["rawSql"]  # quoted for SQL
    assert 'service=~"payment-gateway"' in prom["expr"]  # as is for Prometheus
    assert prom["datasource"] == {"type": "prometheus", "uid": "prom"}  # from the panel
    assert body["from"] == str(int(START.timestamp() * 1000) - 3_600_000)
    [errors, requests] = answer["panels"]
    assert errors == {
        "panel": "Error rate",
        "series": [
            {
                "series": "payment-gateway",
                "points": 2,
                "first": 0.2,
                "last": 18.0,
                "min": 0.2,
                "max": 18.0,
                "mean": 9.1,
                "max_at": "2026-11-28T10:05Z",
            }
        ],
    }
    assert requests == {"panel": "Requests", "error": "datasource not found"}


def test_sql_values_are_quoted_safely():
    fake = FakeGrafana()
    grafana = GrafanaAdapter(
        real_settings(grafana_service_aliases={"Evil": "x') OR ('1'='1"}), fake
    )
    grafana.read("query_metrics", {"service": "evil", "around": "2026-11-28T10:00:00Z"})
    body = json.loads(next(r for r in fake.sent if r.url.endswith("/ds/query")).body or b"")
    assert "IN ('x'') OR (''1''=''1')" in body["queries"][0]["rawSql"]


def test_real_annotations_and_alerts_keep_only_the_service():
    grafana = GrafanaAdapter(real_settings(), FakeGrafana())
    notes = grafana.read(
        "annotations", {"service": "Payment gateway", "around": "2026-11-28T10:00:00Z"}
    )
    assert [a["text"] for a in notes["annotations"]] == ["DEP-3109: 2.4.0"]
    alerts = grafana.read(
        "alerts", {"service": "Payment gateway", "around": "2026-11-28T10:00:00Z"}
    )
    assert alerts["changes"] == [
        {
            "time": "2026-11-28T10:01Z",
            "alert": "High error rate",
            "state": "Alerting",
            "previous": "Pending",
            "values": {"A": 21.6, "C": 1},
        }
    ]


def test_aliases_check_and_no_dashboard():
    fake = FakeGrafana()
    grafana = GrafanaAdapter(
        real_settings(grafana_service_aliases={"Retail POS application": "pos-app"}), fake
    )
    assert grafana.service({"service": "retail pos application"}) == "pos-app"
    assert (
        grafana.check()
        == "Connected to grafana.example:3000; dashboard “Incident Intelligence demo: services”"
    )

    bare = GrafanaAdapter(real_settings(grafana_dashboard_uid=None), fake)
    assert "no metrics" in bare.check()
    assert [op for op, _ in bare.investigation_reads(FACTS)] == ["annotations", "alerts"]
    with pytest.raises(IntegrationError, match="GRAFANA_DASHBOARD_UID"):
        bare.read("query_metrics", {"service": "x"})


def test_registry():
    assert isinstance(
        registry.get_adapter("grafana", Settings(_env_file=None, grafana_adapter="mock")),
        MockGrafanaAdapter,
    )
    assert isinstance(
        registry.get_adapter("grafana", real_settings(), FakeGrafana()), GrafanaAdapter
    )
    assert registry.get_adapter("grafana", real_settings(grafana_token=None)) is None


# --- in an investigation (database) ----------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_the_investigation_cites_grafana(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "grafana_adapter", "mock")
    response = api.post(
        "/api/incidents",
        json={
            "title": "Card payments timing out at the tills",
            "priority": "P1",
            "affected_system": "Payment gateway",
            "started_at": "2026-11-28T10:00:00Z",
        },
    )
    incident_id = response.json()["id"]
    assert upload(api, incident_id, "payments.log", LOG).status_code == 201

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    message = {s["name"]: s["message"] for s in body["steps"]}["external_tools"]
    assert message.startswith("3 of 3 external tool call(s) answered")
    calls = body["tool_calls"]
    assert [(c["server"], c["tool"]) for c in calls] == [
        ("grafana", "query_metrics"),
        ("grafana", "annotations"),
        ("grafana", "alerts"),
    ]
    assert "DEP-3109" in calls[1]["result"]
    assert body["tool_evidence"]["left_out"] == []  # all three fit the budget
    cited = {i for f in body["report"]["content"]["findings"] for i in f["evidence_ids"]}
    assert calls[0]["evidence_id"] in cited
    assert body["report"]["citation_check"]["score"] == 1.0
