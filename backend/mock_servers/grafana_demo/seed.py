"""Fill the local Grafana OSS demo with fictional data (OPS-78).

Run by Docker Compose's `grafana-seed` service (`--profile grafana`), or by
hand: `python -m mock_servers.grafana_demo.seed`. It is safe to run again: it
replaces what it wrote before.

What it writes (all fictional, from the same data as the mock monitoring
server, OPS-69, so it matches Incident Intelligence's sample incidents):

1. **Postgres**, database `monitoring_demo` (created if missing):
   - `service_metrics(time, service, metric, value)`: every 5 minutes around
     each fictional anomaly, plus every service from 6 hours before the seed
     to 3 hours after it (rerun the seed to extend the live demo);
   - `deployments`: the fictional deployments;
   - a **live spike**: the error rate of LIVE_SERVICE rises a few minutes
     after the seed runs and stays high for LIVE_MINUTES, so the provisioned
     alert rule really fires (the webhook story, OPS-80, uses it);
   - a read-only role, `grafana_reader`, that Grafana's data source uses.
2. **Grafana** (HTTP API, admin account): one annotation per deployment,
   tagged `deployment`, the service and `incident-intelligence-demo`.

3. **Grafana alert webhook** (OPS-80), only when GRAFANA_WEBHOOK_SECRET is
   set: a webhook contact point `incident-intelligence` that posts the demo's alerts to
   INCIDENT_INTEL_WEBHOOK_URL with "Authorization: Bearer <secret>", and a
   notification policy route that sends alerts labelled `source=incident-intelligence-demo`
   to it. Done through the API (not a provisioning file) so the secret is
   never written to a file in the repository.

`--token` also creates a *Viewer* service account, `incident-intelligence`, and prints a
new token for GRAFANA_TOKEN in `.env`. It is printed once; Grafana keeps only
its hash.

Settings, from the environment: POSTGRES_HOST, POSTGRES_PORT, POSTGRES_USER,
POSTGRES_PASSWORD (the admin connection), GRAFANA_DB_PASSWORD (the reader's
password), GRAFANA_URL, GRAFANA_ADMIN_USER, GRAFANA_ADMIN_PASSWORD, and for the webhook
GRAFANA_WEBHOOK_SECRET and INCIDENT_INTEL_WEBHOOK_URL.
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from mock_servers.monitoring.data import ANOMALIES, DEPLOYMENTS, SERVICES, Service, metric_value

DATABASE = "monitoring_demo"
READER = "grafana_reader"
DEMO_TAG = "incident-intelligence-demo"
METRICS = (
    "cpu_percent",
    "memory_percent",
    "error_rate_percent",
    "latency_p95_ms",
    "requests_per_min",
)
STEP = timedelta(minutes=5)
AROUND = timedelta(hours=6)
LIVE_SERVICE = "payment-gateway"
LIVE_METRIC = "error_rate_percent"
LIVE_PEAK = 25.0
LIVE_DELAY = timedelta(minutes=2)
LIVE_MINUTES = 120
LIVE_AHEAD = timedelta(hours=3)  # normal values written ahead of time
CONTACT_POINT = "incident-intelligence"
DEFAULT_WEBHOOK_URL = "http://backend:8000/api/integrations/grafana/webhook"

SCHEMA = """
CREATE TABLE IF NOT EXISTS service_metrics (
    time timestamptz NOT NULL,
    service text NOT NULL,
    metric text NOT NULL,
    value double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS service_metrics_metric_time ON service_metrics (metric, time);
CREATE TABLE IF NOT EXISTS deployments (
    id text PRIMARY KEY,
    time timestamptz NOT NULL,
    service text NOT NULL,
    version text NOT NULL,
    previous_version text NOT NULL,
    change text NOT NULL
);
"""


# --- the rows (pure: tested without a database) ---------------------------------------


def _steps(start: datetime, end: datetime, step: timedelta = STEP) -> Iterator[datetime]:
    moment = start.replace(second=0, microsecond=0)
    moment -= timedelta(minutes=moment.minute % int(step.total_seconds() // 60))
    while moment <= end:
        yield moment
        moment += step


def live_value(service: Service, metric: str, when: datetime, seeded_at: datetime) -> float:
    """The live demo spike on top of the normal value."""
    value = metric_value(service, metric, when)
    start = seeded_at + LIVE_DELAY
    end = start + timedelta(minutes=LIVE_MINUTES)
    if service.name == LIVE_SERVICE and metric == LIVE_METRIC and start <= when <= end:
        share = min(1.0, (when - start).total_seconds() / 180)  # 3-minute ramp
        value = round(value + (LIVE_PEAK - value) * share, 2)
    return value


def metric_rows(seeded_at: datetime) -> list[tuple[datetime, str, str, float]]:
    """(time, service, metric, value) rows, without duplicates."""
    services = {service.name: service for service in SERVICES}
    rows: dict[tuple[datetime, str, str], float] = {}
    for anomaly in ANOMALIES:
        service = services[anomaly.service]
        for when in _steps(anomaly.start - AROUND, anomaly.end + AROUND):
            for metric in METRICS:
                rows[(when, service.name, metric)] = metric_value(service, metric, when)
    # Recent history and the next hours for every service (so graphs keep going
    # while the demo runs), then the live window, minute by minute.
    for service in SERVICES:
        for when in _steps(seeded_at - AROUND, seeded_at + LIVE_AHEAD):
            for metric in METRICS:
                rows[(when, service.name, metric)] = metric_value(service, metric, when)
    live = services[LIVE_SERVICE]
    end = seeded_at + LIVE_DELAY + timedelta(minutes=LIVE_MINUTES + 30)
    for when in _steps(seeded_at - timedelta(minutes=30), end, timedelta(minutes=1)):
        for metric in METRICS:
            rows[(when, live.name, metric)] = live_value(live, metric, when, seeded_at)
    return [(when, name, metric, value) for (when, name, metric), value in sorted(rows.items())]


def deployment_rows() -> list[tuple[str, datetime, str, str, str, str]]:
    return [(d.id, d.time, d.service, d.version, d.previous_version, d.change) for d in DEPLOYMENTS]


def annotation_payloads() -> list[dict[str, Any]]:
    """Grafana annotations for the deployments (times in epoch milliseconds)."""
    return [
        {
            "time": int(d.time.timestamp() * 1000),
            "tags": ["deployment", d.service, DEMO_TAG],
            "text": f"{d.id}: {d.service} {d.previous_version} → {d.version}. {d.change}",
        }
        for d in DEPLOYMENTS
    ]


# --- Postgres --------------------------------------------------------------------------


def _connect(database: str):
    import psycopg

    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        user=os.environ.get("POSTGRES_USER", "incident_intel"),
        password=os.environ.get("POSTGRES_PASSWORD", "incident_intel"),
        dbname=database,
        autocommit=True,
    )


def seed_database(seeded_at: datetime) -> int:
    from psycopg import sql

    reader_password = os.environ.get("GRAFANA_DB_PASSWORD", "grafana-reader")
    with _connect("postgres") as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", [DATABASE]
        ).fetchone()
        if not exists:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE)))
        role = admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [READER]).fetchone()
        verb = "ALTER" if role else "CREATE"
        admin.execute(
            sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(READER), sql.Literal(reader_password)
            )
        )
    rows = metric_rows(seeded_at)
    with _connect(DATABASE) as conn:
        conn.execute(SCHEMA)
        with conn.transaction():
            conn.execute("TRUNCATE service_metrics, deployments")
            with conn.cursor() as cursor:
                with cursor.copy(
                    "COPY service_metrics (time, service, metric, value) FROM STDIN"
                ) as copy:
                    for row in rows:
                        copy.write_row(row)
                cursor.executemany(
                    "INSERT INTO deployments (id, time, service, version, previous_version, change)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
                    deployment_rows(),
                )
        reader = sql.Identifier(READER)
        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC"))
        conn.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(DATABASE), reader)
        )
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(reader))
        conn.execute(sql.SQL("GRANT SELECT ON service_metrics, deployments TO {}").format(reader))
    return len(rows)


def contact_point(url: str, secret: str, uid: str | None = None) -> dict[str, Any]:
    """The webhook contact point that sends alerts to Incident Intelligence (OPS-80)."""
    body: dict[str, Any] = {
        "name": CONTACT_POINT,
        "type": "webhook",
        "settings": {
            "url": url,
            "httpMethod": "POST",
            "authorization_scheme": "Bearer",
            "authorization_credentials": secret,
        },
        "disableResolveMessage": False,  # "resolved" notifications too
    }
    if uid:
        body["uid"] = uid
    return body


def with_webhook_route(policies: dict[str, Any]) -> dict[str, Any]:
    """The notification policy tree plus (once) a route that sends the demo's alerts to us."""
    tree = dict(policies or {})
    tree.setdefault("receiver", "grafana-default-email")
    routes = [r for r in tree.get("routes") or [] if r.get("receiver") != CONTACT_POINT]
    routes.insert(
        0,
        {
            "receiver": CONTACT_POINT,
            "object_matchers": [["source", "=", DEMO_TAG]],
            "group_by": ["alertname", "service"],
            "group_wait": "10s",
            "group_interval": "1m",
            "repeat_interval": "1h",
        },
    )
    tree["routes"] = routes
    return tree


# --- Grafana's HTTP API ----------------------------------------------------------------


class Grafana:
    def __init__(self, url: str, user: str, password: str) -> None:
        self.url = url.rstrip("/")
        basic = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        self.headers = {"Authorization": f"Basic {basic}", "Content-Type": "application/json"}

    def call(
        self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None
    ) -> Any:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.url + path, data, {**self.headers, **(headers or {})}, method=method
        )
        with urllib.request.urlopen(request, timeout=15) as answer:  # noqa: S310 (local URL)
            text = answer.read().decode()
        return json.loads(text) if text.strip() else None

    def wait(self, seconds: int = 90) -> None:
        deadline = time.monotonic() + seconds
        while True:
            try:
                if self.call("GET", "/api/health").get("database") == "ok":
                    return
            except (urllib.error.URLError, OSError, ValueError):
                pass
            if time.monotonic() > deadline:
                raise SystemExit(f"Grafana at {self.url} didn't answer within {seconds} s.")
            time.sleep(2)

    def replace_annotations(self) -> int:
        old = self.call("GET", f"/api/annotations?tags={DEMO_TAG}&limit=5000") or []
        for annotation in old:
            self.call("DELETE", f"/api/annotations/{annotation['id']}")
        for payload in annotation_payloads():
            self.call("POST", "/api/annotations", payload)
        return len(annotation_payloads())

    def configure_webhook(self, url: str, secret: str) -> None:
        """Create or update the `incident-intelligence` contact point and its policy route.
        X-Disable-Provenance keeps them editable in Grafana's UI."""
        editable = {"X-Disable-Provenance": "true"}
        base = "/api/v1/provisioning"
        found = self.call("GET", f"{base}/contact-points?name={CONTACT_POINT}") or []
        if found:
            uid = found[0]["uid"]
            self.call(
                "PUT", f"{base}/contact-points/{uid}", contact_point(url, secret, uid), editable
            )
        else:
            self.call("POST", f"{base}/contact-points", contact_point(url, secret), editable)
        policies = self.call("GET", f"{base}/policies") or {}
        self.call("PUT", f"{base}/policies", with_webhook_route(policies), editable)

    def viewer_token(self) -> str:
        """A new token of the Viewer service account (created if missing)."""
        found = self.call("GET", "/api/serviceaccounts/search?query=incident-intelligence") or {}
        accounts = [
            a for a in found.get("serviceAccounts", []) if a.get("name") == "incident-intelligence"
        ]
        if accounts:
            account_id = accounts[0]["id"]
        else:
            account = self.call(
                "POST", "/api/serviceaccounts", {"name": "incident-intelligence", "role": "Viewer"}
            )
            account_id = account["id"]
        name = f"incident-intelligence-{datetime.now(UTC):%Y%m%d%H%M%S}"
        token = self.call("POST", f"/api/serviceaccounts/{account_id}/tokens", {"name": name})
        return str(token["key"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--token", action="store_true", help="print a new Viewer token")
    parser.add_argument("--skip-grafana", action="store_true", help="only fill the database")
    args = parser.parse_args(argv)

    seeded_at = datetime.now(UTC)
    count = seed_database(seeded_at)
    print(f"monitoring_demo: {count} metric rows, {len(DEPLOYMENTS)} deployments.")
    spike = (seeded_at + LIVE_DELAY).strftime("%H:%M UTC")
    print(f"Live demo: {LIVE_SERVICE} {LIVE_METRIC} rises from {spike} for {LIVE_MINUTES} min.")
    if args.skip_grafana:
        return 0
    grafana = Grafana(
        os.environ.get("GRAFANA_URL", "http://127.0.0.1:3000"),
        os.environ.get("GRAFANA_ADMIN_USER", "admin"),
        os.environ.get("GRAFANA_ADMIN_PASSWORD", "incident-intelligence-demo"),
    )
    grafana.wait()
    print(f"Grafana: {grafana.replace_annotations()} deployment annotations.")
    secret = os.environ.get("GRAFANA_WEBHOOK_SECRET", "").strip()
    if secret:
        url = os.environ.get("INCIDENT_INTEL_WEBHOOK_URL") or DEFAULT_WEBHOOK_URL
        grafana.configure_webhook(url, secret)
        print(f"Grafana: the demo's alerts are sent to {url}.")
    else:
        print("Grafana: no GRAFANA_WEBHOOK_SECRET, so alerts aren't sent to Incident Intelligence.")
    if args.token:
        print("GRAFANA_TOKEN for .env (shown once):", grafana.viewer_token())
    return 0


if __name__ == "__main__":
    sys.exit(main())
