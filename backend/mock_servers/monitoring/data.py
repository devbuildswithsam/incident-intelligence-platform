"""Synthetic monitoring data for the mock monitoring MCP server (OPS-69).

Everything here is fictional. It is written to match Incident Intelligence's fictional
sample incidents and evaluation scenarios: the same systems, at the same
times. A good tool result *adds* to the logs (a deployment, a metric jump,
an alert) and never contradicts them. Some systems have nothing unusual on
purpose: real monitoring is often quiet.

Three kinds of data:

- SERVICES: what the monitoring system knows, with the names people use for
  them (Incident Intelligence's `affected_system` values are aliases, so a lookup by an
  incident's affected system works).
- DEPLOYMENTS and ALERTS: fixed lists of events.
- ANOMALIES: how a metric moves away from its normal value around a time.
  `metric_value` turns that into a deterministic series (no randomness, so
  tests and evaluation runs are repeatable).
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime


def t(text: str) -> datetime:
    """A UTC time from '2026-11-26 12:10'."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


@dataclass(frozen=True)
class Service:
    name: str  # the monitoring system's own ID
    display_name: str
    team: str
    aliases: tuple[str, ...] = ()
    # Normal values: cpu %, memory %, error rate %, p95 latency ms, requests/min.
    normal: dict[str, float] = field(default_factory=dict)


def normal(cpu=35.0, memory=55.0, error_rate=0.2, latency_p95_ms=180.0, requests_per_min=1200.0):
    return {
        "cpu_percent": cpu,
        "memory_percent": memory,
        "error_rate_percent": error_rate,
        "latency_p95_ms": latency_p95_ms,
        "requests_per_min": requests_per_min,
    }


SERVICES: list[Service] = [
    Service(
        "rpt-db-02",
        "Reporting server",
        "data-platform",
        ("Reporting server (rpt-db-02)", "reporting server"),
        normal(20, 60, 0.0, 40, 90),
    ),
    Service(
        "label-printing",
        "Label printing service",
        "store-systems",
        ("Label printing service",),
        normal(15, 40, 0.1, 120, 300),
    ),
    Service(
        "store-wan-west",
        "Store WAN links (west region)",
        "network",
        ("Store WAN links (west region)", "store wan"),
        normal(10, 30, 0.1, 35, 5000),
    ),
    Service(
        "loyalty-service",
        "Loyalty service",
        "customer",
        ("Loyalty service", "loyalty points consumer"),
        normal(30, 50, 0.1, 150, 800),
    ),
    Service(
        "inventory-db",
        "Inventory database",
        "data-platform",
        ("Inventory database",),
        normal(40, 65, 0.0, 25, 4000),
    ),
    Service(
        "payment-gateway",
        "Payment gateway",
        "payments",
        ("Payment gateway",),
        normal(45, 60, 0.2, 320, 2400),
    ),
    Service(
        "identity-provider",
        "Identity provider (SSO)",
        "security",
        ("Identity provider (SSO)", "sso", "identity provider"),
        normal(25, 45, 0.1, 90, 1500),
    ),
    Service(
        "internal-api-gateway",
        "Internal API gateway",
        "platform",
        ("Internal API gateway", "api gateway"),
        normal(30, 40, 0.1, 60, 9000),
    ),
    Service(
        "notification-service",
        "Notification service",
        "customer",
        ("Notification service",),
        normal(20, 45, 0.3, 200, 600),
    ),
    Service(
        "inventory-sync",
        "Inventory sync service",
        "supply-chain",
        ("Inventory sync service",),
        normal(25, 50, 0.2, 400, 150),
    ),
    Service(
        "orders-db-replica",
        "Orders database (replica)",
        "data-platform",
        ("Orders database (replica)", "orders replica"),
        normal(35, 70, 0.0, 20, 3000),
    ),
    Service(
        "staging-k8s",
        "Staging Kubernetes cluster",
        "platform",
        ("Staging Kubernetes cluster", "staging cluster"),
        normal(50, 60, 0.3, 50, 7000),
    ),
    Service(
        "mobile-checkout-api",
        "Mobile checkout API",
        "checkout",
        ("Mobile checkout API",),
        normal(40, 55, 0.2, 250, 1800),
    ),
    Service(
        "pos-receipt-printers",
        "POS receipt printers",
        "store-systems",
        ("POS receipt printers",),
        normal(5, 20, 0.5, 300, 400),
    ),
    Service(
        "pos-app",
        "Retail POS application",
        "store-systems",
        ("Retail POS application", "pos"),
        normal(35, 50, 0.2, 450, 3500),
    ),
    Service(
        "fulfilment-service",
        "Fulfilment service",
        "supply-chain",
        ("Fulfilment service",),
        normal(30, 50, 0.1, 200, 700),
    ),
    Service(
        "price-import",
        "Price import job",
        "pricing",
        ("Price import job",),
        normal(10, 30, 0.0, 0, 0),
    ),
    Service(
        "partner-bridge",
        "Partner bridge service",
        "integrations",
        ("Partner bridge service",),
        normal(20, 40, 0.1, 300, 250),
    ),
    Service(
        "checkout-web",
        "Checkout web service",
        "checkout",
        ("Checkout web service",),
        normal(45, 65, 0.2, 600, 2600),
    ),
    Service(
        "order-api",
        "Order API",
        "orders",
        ("Order API", "Order API (behind the edge proxy)", "order-api"),
        normal(40, 55, 0.2, 220, 2000),
    ),
    # OPS-90's evaluation scenarios (17-24). Quiet on purpose: no deployments
    # or alerts, so the scenarios are judged on their logs (and documents).
    Service("catalog-api", "Product catalog API", "catalog", ("Product catalog API",),
            normal(40, 55, 0.2, 150, 3000)),
    Service("login-service", "Login service", "identity", ("Login service",),
            normal(25, 45, 0.3, 120, 1500)),
    Service("checkout-api", "Checkout API", "checkout", ("Checkout API",),
            normal(40, 60, 0.2, 250, 1800)),
    Service("report-api", "Reporting API", "data-platform", ("Reporting API",),
            normal(20, 50, 0.1, 900, 60)),
    Service("invoice-service", "Invoice service", "finance-systems", ("Invoice service",),
            normal(15, 40, 0.0, 300, 80)),
    Service("settlement-job", "Settlement export job", "payments", ("Settlement export job",),
            normal(10, 35, 0.0, 0, 0)),
    Service("webhook-receiver", "Partner webhook receiver", "integrations",
            ("Partner webhook receiver",), normal(15, 35, 0.1, 80, 400)),
    Service("giftcard-api", "Gift card service", "payments", ("Gift card service",),
            normal(25, 50, 0.1, 90, 600)),
]  # fmt: skip


@dataclass(frozen=True)
class Deployment:
    id: str
    service: str
    version: str
    previous_version: str
    time: datetime
    author: str
    change: str


# Deployments and configuration changes. The ones near an incident match its
# logs exactly (version, time); the others are ordinary background releases.
DEPLOYMENTS: list[Deployment] = [
    Deployment(
        "DEP-3101",
        "label-printing",
        "config staging-config@4e1c9a2",
        "staging-config@91b0d3e",
        t("2026-10-06 10:55"),
        "release-bot",
        "Configuration change: locale.default",
    ),
    Deployment(
        "DEP-3102",
        "loyalty-service",
        "5.2.1",
        "5.2.0",
        t("2026-10-13 09:30"),
        "ci-pipeline",
        "Bug fixes in points rounding",
    ),
    Deployment(
        "DEP-3103",
        "inventory-db",
        "migration 0147",
        "migration 0146",
        t("2026-10-20 08:40"),
        "dba-oncall",
        "Schema migration: drop and rebuild indexes on stock_levels",
    ),
    Deployment(
        "DEP-3104",
        "payment-gateway",
        "2.3.7",
        "2.3.6",
        t("2026-10-21 11:00"),
        "ci-pipeline",
        "Logging improvements",
    ),
    Deployment(
        "DEP-3105",
        "identity-provider",
        "11.4.2",
        "11.4.1",
        t("2026-10-29 22:00"),
        "ci-pipeline",
        "Dependency updates",
    ),
    Deployment(
        "DEP-3106",
        "inventory-sync",
        "1.9.0",
        "1.8.4",
        t("2026-11-12 10:15"),
        "ci-pipeline",
        "Sync all stores every 15 minutes (was hourly)",
    ),
    Deployment(
        "DEP-3107",
        "staging-k8s",
        "coredns 1.12.1",
        "coredns 1.11.3",
        t("2026-11-20 16:00"),
        "platform-oncall",
        "Cluster add-on upgrade",
    ),
    Deployment(
        "DEP-3108",
        "mobile-checkout-api",
        "3.8.0",
        "3.7.4",
        t("2026-11-26 12:10"),
        "ci-pipeline",
        "Delivery slot selection at checkout (build 3.8.0-41, commit 9f2c1ab)",
    ),
    Deployment(
        "DEP-3109",
        "payment-gateway",
        "2.4.0",
        "2.3.7",
        t("2026-11-28 09:57"),
        "ci-pipeline",
        "Acquirer client upgrade; connection settings moved to defaults",
    ),
    Deployment(
        "DEP-3110",
        "pos-app",
        "7.1.3",
        "7.1.2",
        t("2026-11-25 07:00"),
        "ci-pipeline",
        "Receipt layout tweaks",
    ),
    Deployment(
        "DEP-3111",
        "price-import",
        "4.0.0",
        "3.6.2",
        t("2026-11-29 18:00"),
        "ci-pipeline",
        "New supplier feed parser",
    ),
    Deployment(
        "DEP-3112",
        "checkout-web",
        "12.3.0",
        "12.2.5",
        t("2026-11-30 11:00"),
        "ci-pipeline",
        "Session cache library upgrade",
    ),
    Deployment(
        "DEP-3113",
        "fulfilment-service",
        "2.11.0",
        "2.10.3",
        t("2026-11-27 15:00"),
        "ci-pipeline",
        "Batching of shipment events",
    ),
]


@dataclass(frozen=True)
class Alert:
    id: str
    service: str
    severity: str  # critical | warning | info
    title: str
    fired_at: datetime
    resolved_at: datetime | None = None


ALERTS: list[Alert] = [
    Alert(
        "ALR-2001",
        "rpt-db-02",
        "critical",
        "Disk /var/lib/pgsql above 95%",
        t("2026-10-02 02:58"),
        t("2026-10-02 05:40"),
    ),
    Alert(
        "ALR-2002",
        "loyalty-service",
        "warning",
        "Queue loyalty.purchases depth above 10,000",
        t("2026-10-15 18:20"),
        t("2026-10-15 20:05"),
    ),
    Alert(
        "ALR-2003",
        "inventory-db",
        "warning",
        "Average query time above 500 ms",
        t("2026-10-20 09:05"),
        t("2026-10-20 11:30"),
    ),
    Alert(
        "ALR-2004",
        "payment-gateway",
        "critical",
        "DB connection pool usage at 100%",
        t("2026-10-24 19:00"),
        t("2026-10-24 20:10"),
    ),
    Alert(
        "ALR-2005",
        "internal-api-gateway",
        "critical",
        "TLS handshake failures above 50%",
        t("2026-11-07 00:01"),
        t("2026-11-07 02:15"),
    ),
    Alert(
        "ALR-2006",
        "inventory-sync",
        "warning",
        "HTTP 429 responses from partner API",
        t("2026-11-14 06:02"),
        t("2026-11-14 09:00"),
    ),
    Alert(
        "ALR-2007",
        "mobile-checkout-api",
        "critical",
        "5xx error rate above 20%",
        t("2026-11-26 12:13"),
        t("2026-11-26 13:05"),
    ),
    Alert(
        "ALR-2008",
        "pos-app",
        "critical",
        "Payment authorisation p95 above 10 s",
        t("2026-11-28 10:03"),
        None,
    ),
    Alert(
        "ALR-2009",
        "payment-gateway",
        "warning",
        "Acquirer client connection wait time above 2 s",
        t("2026-11-28 10:01"),
        None,
    ),
    Alert(
        "ALR-2010",
        "fulfilment-service",
        "warning",
        "Queue shipments.events depth above 50,000",
        t("2026-11-29 14:10"),
        None,
    ),
    Alert(
        "ALR-2011", "checkout-web", "warning", "p95 latency above 2 s", t("2026-12-02 17:35"), None
    ),
    Alert(
        "ALR-2012",
        "order-api",
        "critical",
        "Health check failing on 2 of 3 instances",
        t("2026-12-03 08:09"),
        None,
    ),
    Alert(
        "ALR-2013",
        "order-api",
        "warning",
        "Container restarts above 3 in 10 minutes",
        t("2026-12-03 08:12"),
        None,
    ),
]


@dataclass(frozen=True)
class Anomaly:
    """A metric moves from normal to `peak` over `ramp_minutes` from `start`,
    holds until `end`, then returns to normal."""

    service: str
    metric: str
    start: datetime
    end: datetime
    peak: float
    ramp_minutes: int = 10


ANOMALIES: list[Anomaly] = [
    Anomaly("rpt-db-02", "error_rate_percent", t("2026-10-02 03:05"), t("2026-10-02 05:40"), 35),
    Anomaly(
        "loyalty-service", "memory_percent", t("2026-10-15 17:20"), t("2026-10-15 18:04"), 99, 40
    ),
    Anomaly("loyalty-service", "cpu_percent", t("2026-10-15 18:05"), t("2026-10-15 20:00"), 0, 1),
    Anomaly("inventory-db", "latency_p95_ms", t("2026-10-20 08:45"), t("2026-10-20 11:30"), 2400),
    Anomaly("inventory-db", "cpu_percent", t("2026-10-20 08:45"), t("2026-10-20 11:30"), 92),
    Anomaly(
        "payment-gateway",
        "requests_per_min",
        t("2026-10-24 18:30"),
        t("2026-10-24 20:30"),
        4100,
        30,
    ),
    Anomaly(
        "payment-gateway", "latency_p95_ms", t("2026-10-24 19:00"), t("2026-10-24 20:10"), 9000
    ),
    Anomaly(
        "payment-gateway", "error_rate_percent", t("2026-10-24 19:00"), t("2026-10-24 20:10"), 18
    ),
    Anomaly(
        "internal-api-gateway",
        "error_rate_percent",
        t("2026-11-07 00:00"),
        t("2026-11-07 02:15"),
        62,
        1,
    ),
    Anomaly(
        "inventory-sync", "error_rate_percent", t("2026-11-14 06:00"), t("2026-11-14 09:00"), 40
    ),
    Anomaly("staging-k8s", "latency_p95_ms", t("2026-11-23 08:00"), t("2026-11-23 10:00"), 900),
    Anomaly(
        "mobile-checkout-api",
        "error_rate_percent",
        t("2026-11-26 12:11"),
        t("2026-11-26 13:05"),
        34,
        2,
    ),
    Anomaly(
        "payment-gateway", "latency_p95_ms", t("2026-11-28 09:59"), t("2026-11-28 12:00"), 11000, 3
    ),
    Anomaly("pos-app", "latency_p95_ms", t("2026-11-28 10:00"), t("2026-11-28 12:00"), 14000, 3),
    Anomaly("pos-app", "error_rate_percent", t("2026-11-28 10:02"), t("2026-11-28 12:00"), 22, 3),
    Anomaly(
        "fulfilment-service", "cpu_percent", t("2026-11-29 13:50"), t("2026-11-29 18:00"), 95, 15
    ),
    Anomaly(
        "checkout-web", "latency_p95_ms", t("2026-12-02 17:25"), t("2026-12-02 19:00"), 2600, 15
    ),
    Anomaly("order-api", "memory_percent", t("2026-12-03 07:40"), t("2026-12-03 08:08"), 97, 25),
    Anomaly("order-api", "error_rate_percent", t("2026-12-03 08:08"), t("2026-12-03 09:30"), 28, 2),
]


def metric_value(service: Service, metric: str, when: datetime) -> float:
    """The metric's value at `when`: normal, unless an anomaly is under way.

    A small fixed wobble (by minute of the hour) keeps quiet graphs from being
    flat lines, without any randomness."""
    base = service.normal[metric]
    value = base * (1 + 0.03 * ((when.minute % 15) - 7) / 7)
    for anomaly in ANOMALIES:
        if anomaly.service != service.name or anomaly.metric != metric:
            continue
        if anomaly.start <= when <= anomaly.end:
            minutes = (when - anomaly.start).total_seconds() / 60
            share = min(1.0, minutes / max(anomaly.ramp_minutes, 1))
            value = base + (anomaly.peak - base) * share
    return round(max(value, 0.0), 2)
