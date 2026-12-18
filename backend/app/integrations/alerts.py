"""Alerts that open incidents (OPS-80): the shape every source is turned into.

A source (Grafana's webhook, or polling Grafana) sends alerts in its own
format; its parser turns each one into an AlertNotice, and
AlertTriggerService turns notices into incidents. Alert text comes from
outside: it is stored as data and shown, never followed as instructions.
"""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class AlertNotice:
    source: str  # "grafana"
    key: str  # the alert's identity (fingerprint): the same alert, the same key
    state: str  # "firing" or "resolved"
    title: str
    affected_system: str
    priority: str  # P1 .. P4
    environment: str
    started_at: datetime | None
    description: str
    labels: dict[str, str] = field(default_factory=dict)
