"""The local Grafana OSS demo (OPS-78): the seed's fictional data, the
provisioning files and the Compose profile.

Grafana itself isn't started here (CI has no profile services); these tests
check what it is given. `docker compose --profile grafana up -d` is the
end-to-end check (see docs/development.md).
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from mock_servers.grafana_demo import seed
from mock_servers.monitoring.data import DEPLOYMENTS, SERVICES

ROOT = Path(__file__).resolve().parents[2]
GRAFANA = ROOT / "grafana"
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def test_metric_rows_match_the_mock_monitoring_data():
    rows = seed.metric_rows(NOW)
    keys = [(when, service, metric) for when, service, metric, _ in rows]
    assert len(keys) == len(set(keys))  # no duplicates
    assert {metric for _, _, metric, _ in rows} == set(seed.METRICS)
    assert {service for _, service, _, _ in rows} == {s.name for s in SERVICES}
    # The payment gateway's latency during the fictional 2026-11-28 incident.
    peak = [
        value
        for when, service, metric, value in rows
        if service == "payment-gateway"
        and metric == "latency_p95_ms"
        and when == datetime(2026, 11, 28, 11, 0, tzinfo=UTC)
    ]
    assert peak == [11000.0]


def test_the_live_spike_starts_after_the_seed_and_crosses_the_alert_threshold():
    live = {s.name: s for s in SERVICES}[seed.LIVE_SERVICE]
    before = seed.live_value(live, seed.LIVE_METRIC, NOW, NOW)
    during = seed.live_value(live, seed.LIVE_METRIC, NOW + timedelta(minutes=10), NOW)
    after = seed.live_value(live, seed.LIVE_METRIC, NOW + timedelta(hours=3), NOW)
    assert before < 10 < during == seed.LIVE_PEAK
    assert after < 10
    other = {s.name: s for s in SERVICES}["pos-app"]
    assert seed.live_value(other, seed.LIVE_METRIC, NOW + timedelta(minutes=10), NOW) < 10


def test_deployments_and_annotations():
    assert len(seed.deployment_rows()) == len(DEPLOYMENTS)
    annotations = seed.annotation_payloads()
    assert annotations[0]["tags"][0] == "deployment"
    assert all(seed.DEMO_TAG in a["tags"] for a in annotations)
    assert all(isinstance(a["time"], int) for a in annotations)


def test_provisioning_files():
    source = yaml.safe_load(
        (GRAFANA / "provisioning/datasources/incident-intelligence-demo.yaml").read_text()
    )
    [ds] = source["datasources"]
    assert ds["uid"] == "incident-intelligence-demo-pg" and ds["user"] == seed.READER
    assert ds["jsonData"]["database"] == seed.DATABASE
    assert ds["secureJsonData"]["password"] == "$GRAFANA_DB_PASSWORD"  # never a literal

    rules = yaml.safe_load(
        (GRAFANA / "provisioning/alerting/incident-intelligence-demo.yaml").read_text()
    )
    [rule] = rules["groups"][0]["rules"]
    assert rule["data"][0]["datasourceUid"] == "incident-intelligence-demo-pg"
    assert rule["data"][1]["model"]["conditions"][0]["evaluator"] == {"type": "gt", "params": [10]}
    assert "$$" not in json.dumps(rule)  # alerting files aren't env-interpolated

    dashboard = json.loads(
        (GRAFANA / "dashboards/incident-intelligence-demo.json").read_text(encoding="utf-8")
    )
    assert dashboard["uid"] == "incident-intelligence-demo"
    assert all("$__timeFilter(time)" in p["targets"][0]["rawSql"] for p in dashboard["panels"])


def test_the_compose_profile_is_optional_and_local():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    for name in ("grafana", "grafana-seed"):
        assert services[name]["profiles"] == ["grafana"]  # not in the default stack
    # Local only; the host port can be changed in .env (OPS-94), 3000 by default.
    assert services["grafana"]["ports"] == ["127.0.0.1:${GRAFANA_PORT:-3000}:3000"]
    env = services["grafana"]["environment"]
    assert env["GF_ANALYTICS_REPORTING_ENABLED"] == "false"
    assert env["GF_USERS_ALLOW_SIGN_UP"] == "false"
    assert all("profiles" not in services[name] for name in ("db", "backend", "worker", "frontend"))


def test_the_webhook_contact_point_and_route():
    body = seed.contact_point("http://backend:8000/api/integrations/grafana/webhook", "s" * 20)
    assert body["type"] == "webhook" and body["settings"]["authorization_scheme"] == "Bearer"
    assert body["settings"]["authorization_credentials"] == "s" * 20
    assert "uid" not in body and seed.contact_point("u", "s", "abc")["uid"] == "abc"

    mine = {"receiver": "someone", "object_matchers": [["team", "=", "x"]]}
    tree = seed.with_webhook_route({"receiver": "grafana-default-email", "routes": [mine]})
    tree = seed.with_webhook_route(tree)  # rerunning the seed adds no second route
    assert [r["receiver"] for r in tree["routes"]] == [seed.CONTACT_POINT, "someone"]
    assert tree["routes"][0]["object_matchers"] == [["source", "=", seed.DEMO_TAG]]
    assert seed.with_webhook_route({})["receiver"] == "grafana-default-email"

    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    env = compose["services"]["grafana-seed"]["environment"]
    assert env["GRAFANA_WEBHOOK_SECRET"] == "${GRAFANA_WEBHOOK_SECRET:-}"  # never a default
