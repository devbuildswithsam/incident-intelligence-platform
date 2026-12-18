"""Grafana alerts as AlertNotices (OPS-80).

Two inputs, one result:
- `from_webhook`: the JSON Grafana's webhook contact point POSTs
  (`{"status": ..., "alerts": [{"status", "labels", "annotations",
  "startsAt", "fingerprint", "values", ...}]}`);
- `from_alertmanager`: what polling gets from Grafana's alert list,
  `GET /api/alertmanager/grafana/api/v2/alerts` (only firing alerts).

Mapping:
- affected system: the GRAFANA_ALERT_SERVICE_LABEL label ("service"), turned
  back through GRAFANA_SERVICE_ALIASES ("pos-app" -> "Retail POS
  application"), else made readable ("payment-gateway" -> "Payment gateway");
- priority: a `priority` label (P1..P4), else `severity` (critical -> P1,
  high -> P2, warning -> P3, info -> P4), else GRAFANA_ALERT_DEFAULT_PRIORITY;
- title: the `summary` annotation, else "<alertname> on <service>";
- the key is Grafana's fingerprint (a hash of the labels), or our own hash of
  the labels when it is missing.
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.integrations.adapters.grafana.common import excerpt
from app.integrations.alerts import AlertNotice

SOURCE = "grafana"
MAX_ALERTS = 100
SEVERITY = {
    "critical": "P1",
    "high": "P2",
    "major": "P2",
    "error": "P2",
    "warning": "P3",
    "medium": "P3",
    "minor": "P3",
    "info": "P4",
    "low": "P4",
}
ENVIRONMENTS = {
    "production": "production",
    "prod": "production",
    "staging": "staging",
    "stage": "staging",
    "test": "test",
    "development": "development",
    "dev": "development",
}
HIDDEN_LABELS = ("__alert_rule_uid__", "__alert_rule_namespace_uid__", "grafana_folder")


def _strings(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k)[:100]: str(v)[:300] for k, v in list(value.items())[:30]}


def _time(value: Any) -> datetime | None:
    """Grafana's times; "0001-01-01T00:00:00Z" means "none"."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.year < 2000:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def readable(name: str) -> str:
    """ "payment-gateway" -> "Payment gateway"."""
    words = name.replace("-", " ").replace("_", " ").split()
    text = " ".join(words)
    return text[:1].upper() + text[1:]


class AlertParser:
    def __init__(self, settings: Settings) -> None:
        self.service_label = settings.grafana_alert_service_label
        self.default_priority = settings.grafana_alert_default_priority
        # Grafana's name -> the affected system's name (aliases, read backwards).
        self.systems = {
            grafana.strip().lower(): system
            for system, grafana in settings.grafana_service_aliases.items()
        }

    def system(self, labels: dict[str, str]) -> str:
        service = labels.get(self.service_label, "").strip()
        if not service:
            return "Unknown (from a Grafana alert)"
        return (self.systems.get(service.lower()) or readable(service))[:200]

    def priority(self, labels: dict[str, str]) -> str:
        wanted = labels.get("priority", "").strip().upper()
        if wanted in ("P1", "P2", "P3", "P4"):
            return wanted
        return SEVERITY.get(labels.get("severity", "").strip().lower(), self.default_priority)

    @staticmethod
    def key(alert: dict[str, Any], labels: dict[str, str]) -> str:
        fingerprint = str(alert.get("fingerprint") or "").strip()
        if fingerprint:
            return fingerprint[:200]
        return hashlib.sha256(json.dumps(labels, sort_keys=True).encode()).hexdigest()[:32]

    def notice(self, alert: dict[str, Any], state: str) -> AlertNotice:
        labels = _strings(alert.get("labels"))
        notes = _strings(alert.get("annotations"))
        name = labels.get("alertname", "Grafana alert")
        system = self.system(labels)
        title = notes.get("summary") or f"{name} on {labels.get(self.service_label) or system}"
        values = alert.get("values") if isinstance(alert.get("values"), dict) else {}
        numbers = [
            f"{k}={round(v, 2)}" for k, v in list(values.items())[:10] if isinstance(v, int | float)
        ]
        shown = {k: v for k, v in labels.items() if k not in HIDDEN_LABELS}
        lines = [
            "Opened automatically from a Grafana alert. Alert text is shown as received.",
            f"Alert: {excerpt(name, 120)}",
        ]
        if notes.get("summary"):
            lines.append(f"Summary: {excerpt(notes['summary'], 300)}")
        if notes.get("description"):
            lines.append(f"Description: {excerpt(notes['description'], 1000)}")
        if numbers:
            lines.append(f"Values: {', '.join(numbers)}")
        lines.append("Labels: " + ", ".join(f"{k}={v}" for k, v in sorted(shown.items())))
        if alert.get("generatorURL"):
            lines.append(f"Source: {excerpt(str(alert['generatorURL']), 300)}")
        environment = labels.get("environment") or labels.get("env") or ""
        return AlertNotice(
            source=SOURCE,
            key=self.key(alert, labels),
            state=state,
            title=excerpt(title, 200),
            affected_system=system,
            priority=self.priority(labels),
            environment=ENVIRONMENTS.get(environment.strip().lower(), "production"),
            started_at=_time(alert.get("startsAt")),
            description="\n".join(lines)[:4000],
            labels=shown,
        )

    def from_webhook(self, payload: dict[str, Any]) -> list[AlertNotice]:
        alerts = payload.get("alerts") if isinstance(payload, dict) else None
        notices = []
        for alert in (alerts if isinstance(alerts, list) else [])[:MAX_ALERTS]:
            if not isinstance(alert, dict):
                continue
            state = str(alert.get("status") or payload.get("status") or "").lower()
            if state in ("firing", "resolved"):
                notices.append(self.notice(alert, state))
        return notices

    def from_alertmanager(self, alerts: Any) -> list[AlertNotice]:
        notices = []
        for alert in (alerts if isinstance(alerts, list) else [])[:MAX_ALERTS]:
            if not isinstance(alert, dict):
                continue
            status = alert.get("status") if isinstance(alert.get("status"), dict) else {}
            if status.get("state", "active") == "active":
                notices.append(self.notice(alert, "firing"))
        return notices
