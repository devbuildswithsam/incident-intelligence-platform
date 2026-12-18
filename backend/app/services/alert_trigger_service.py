"""Alerts open incidents (OPS-80): Grafana's webhook and the polling job.

For each AlertNotice:
- **firing**, no open incident for this alert: a new incident (status New),
  remembering the alert (trigger_source, trigger_key);
- **firing**, an open incident already exists: no duplicate. Its
  trigger_state goes back to "firing" if it was "resolved";
- **resolved**, an open incident exists: trigger_state becomes "resolved".
  The incident's *status* doesn't change: that is the engineers' decision;
- **resolved** without an open incident: ignored.

"Open" means not Resolved or Closed, so an alert that fires again after its
incident was closed opens a new one. A partial unique index backs the "no
duplicate" rule even when two notifications arrive at the same moment.

Every created or changed incident is audited (actor "grafana" for the
webhook, "grafana-poller" for polling). A repeat that changes nothing only
updates trigger_seen_at.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.integrations.adapters import registry
from app.integrations.adapters.grafana.alerts import AlertParser
from app.integrations.adapters.grafana.real import GrafanaAdapter
from app.integrations.alerts import AlertNotice
from app.integrations.http import IntegrationError, Transport
from app.models.incident import (
    Incident,
    IncidentEnvironment,
    IncidentPriority,
)
from app.repositories.incident_repository import IncidentRepository
from app.services.audit_service import AuditService, snapshot
from app.services.incident_index_service import IncidentIndexService

logger = logging.getLogger(__name__)

ENTITY = "incident"
# trigger_seen_at changes on every repeat; the audit trail records real changes.
NOT_AUDITED = frozenset({"created_at", "updated_at", "trigger_seen_at"})


@dataclass(frozen=True)
class TriggerOutcome:
    key: str
    state: str
    outcome: str  # created / updated / unchanged / ignored
    incident_id: int | None = None
    external_ref: str | None = None


def _now() -> datetime:
    return datetime.now(UTC)


class AlertTriggerService:
    def __init__(self, session: Session, actor: str = "grafana") -> None:
        self.session = session
        self.incidents = IncidentRepository(session)
        self.audit = AuditService(session, actor=actor)

    def receive(self, notices: list[AlertNotice]) -> list[TriggerOutcome]:
        return [self._receive(notice) for notice in notices]

    def _receive(self, notice: AlertNotice, retry: bool = True) -> TriggerOutcome:
        incident = self.incidents.find_open_trigger(notice.source, notice.key)
        if incident is None:
            if notice.state != "firing":
                return TriggerOutcome(notice.key, notice.state, "ignored")
            try:
                return self._create(notice)
            except IntegrityError:
                # Another notification created it a moment ago: update that one.
                self.session.rollback()
                if not retry:
                    raise
                return self._receive(notice, retry=False)
        return self._update(incident, notice)

    def _create(self, notice: AlertNotice) -> TriggerOutcome:
        now = _now()
        started = min(notice.started_at, now) if notice.started_at else now
        title = notice.title.strip()
        incident = self.incidents.add(
            Incident(
                title=title if len(title) >= 3 else "Grafana alert",
                description=notice.description,
                priority=IncidentPriority(notice.priority),
                affected_system=notice.affected_system,
                environment=IncidentEnvironment(notice.environment),
                started_at=started,
                detected_at=now,
                trigger_source=notice.source,
                trigger_key=notice.key,
                trigger_state="firing",
                trigger_seen_at=now,
            )
        )
        self.session.flush()  # the unique index may refuse it here
        self.audit.record_created(
            ENTITY,
            incident.id,
            snapshot(incident),
            note=f"Opened by a {notice.source.capitalize()} alert ({notice.key}).",
        )
        self.session.commit()
        IncidentIndexService(self.session).queue_embed(incident.id)
        logger.info("Alert %s opened incident %s", notice.key, incident.external_ref)
        return TriggerOutcome(
            notice.key, notice.state, "created", incident.id, incident.external_ref
        )

    def _update(self, incident: Incident, notice: AlertNotice) -> TriggerOutcome:
        before = snapshot(incident, exclude=NOT_AUDITED)
        incident.trigger_seen_at = _now()
        changed = incident.trigger_state != notice.state
        incident.trigger_state = notice.state
        self.session.flush()
        if changed:
            note = (
                f"The {notice.source.capitalize()} alert resolved; the incident's status is for "
                "an engineer to change."
                if notice.state == "resolved"
                else f"The {notice.source.capitalize()} alert is firing again."
            )
            after = snapshot(incident, exclude=NOT_AUDITED)
            self.audit.record_changes(
                ENTITY, incident.id, before, after, action="incident.trigger_updated", note=note
            )
        self.session.commit()
        return TriggerOutcome(
            notice.key,
            notice.state,
            "updated" if changed else "unchanged",
            incident.id,
            incident.external_ref,
        )


def poll_grafana(
    session: Session, settings: Settings | None = None, transport: Transport | None = None
) -> list[TriggerOutcome]:
    """Ask Grafana for its firing alerts and handle them like webhook
    notifications (GRAFANA_POLL_SECONDS; the worker calls it). Needs the real
    Grafana adapter; polling only sees *firing* alerts, so it never marks an
    alert resolved (the webhook does)."""
    settings = settings or get_settings()
    adapter = registry.get_adapter("grafana", settings, transport)
    if not isinstance(adapter, GrafanaAdapter):
        logger.warning("GRAFANA_POLL_SECONDS is set but the real Grafana adapter isn't configured")
        return []
    try:
        alerts = adapter.firing_alerts()
    except IntegrationError as error:
        logger.warning("Polling Grafana's alerts failed: %s", error)
        return []
    notices = AlertParser(settings).from_alertmanager(alerts)
    return AlertTriggerService(session, actor="grafana-poller").receive(notices)
