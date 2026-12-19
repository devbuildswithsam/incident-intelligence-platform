"""Grafana alerts open incidents (OPS-80): the webhook, the parser and polling.

The payloads have the shape Grafana's webhook contact point sends (taken from
the local Grafana demo, OPS-78). Polling gets a fake Grafana transport.
"""

import json
from datetime import UTC, datetime

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.integrations.adapters.grafana.alerts import AlertParser, readable
from app.integrations.http import HttpRequest, HttpResponse
from app.models.audit_event import AuditEvent
from app.models.incident import Incident
from app.repositories.incident_repository import IncidentRepository
from app.services.alert_trigger_service import AlertTriggerService, poll_grafana

SECRET = "webhook-secret-for-tests-0001"
AUTH = {"Authorization": f"Bearer {SECRET}"}
URL = "/api/integrations/grafana/webhook"


def alert(status: str = "firing", fingerprint: str = "fp-pay-001", **labels: str) -> dict:
    return {
        "status": status,
        "labels": {
            "alertname": "High error rate",
            "service": "payment-gateway",
            "severity": "critical",
            "grafana_folder": "Incident Intelligence demo",
            **labels,
        },
        "annotations": {
            "summary": "Error rate above 10% on payment-gateway",
            "description": "Fictional demo data: the error rate of payment-gateway is 25%.",
        },
        "startsAt": "2026-12-01T09:58:00Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "generatorURL": "http://localhost:3000/alerting/grafana/incident-intelligence-high-error-rate/view",
        "fingerprint": fingerprint,
        "values": {"A": 25.0, "C": 1},
    }


def notification(*alerts: dict) -> dict:
    return {
        "receiver": "incident-intelligence",
        "status": alerts[0]["status"],
        "alerts": list(alerts),
    }


@pytest.fixture
def webhook_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "grafana_webhook_secret", SecretStr(SECRET))


def settings(**extra) -> Settings:
    return Settings(_env_file=None, **extra)


# --- the parser (no database) ---------------------------------------------------------


def test_a_firing_alert_becomes_a_notice():
    [notice] = AlertParser(settings()).from_webhook(notification(alert()))
    assert notice.source == "grafana" and notice.key == "fp-pay-001"
    assert notice.state == "firing"
    assert notice.title == "Error rate above 10% on payment-gateway"
    assert notice.affected_system == "Payment gateway"
    assert notice.priority == "P1"  # severity critical
    assert notice.environment == "production"
    assert notice.started_at == datetime(2026, 12, 1, 9, 58, tzinfo=UTC)
    assert "Values: A=25.0, C=1" in notice.description
    assert "grafana_folder" not in notice.labels


def test_mapping_rules():
    parser = AlertParser(
        settings(
            grafana_service_aliases={"Retail POS application": "pos-app"},
            grafana_alert_default_priority="P3",
        )
    )
    raw = alert(service="pos-app", severity="unknown", environment="stage")
    raw["annotations"] = {}
    del raw["fingerprint"]
    [notice] = parser.from_webhook(notification(raw))
    assert notice.affected_system == "Retail POS application"  # the alias, read backwards
    assert notice.priority == "P3"  # unknown severity -> the default
    assert notice.environment == "staging"
    assert notice.title == "High error rate on pos-app"
    assert len(notice.key) == 32  # no fingerprint: a hash of the labels
    assert parser.priority({"priority": "p4", "severity": "critical"}) == "P4"
    assert parser.system({}) == "Unknown (from a Grafana alert)"
    assert readable("checkout_api-v2") == "Checkout api v2"


def test_junk_is_skipped():
    parser = AlertParser(settings())
    assert parser.from_webhook({"alerts": "nope"}) == []
    assert parser.from_webhook({"alerts": [1, {"status": "pending"}]}) == []
    many = notification(*[alert(fingerprint=f"fp-{i}") for i in range(150)])
    assert len(parser.from_webhook(many)) == 100  # a limit per notification


def test_settings_rules():
    with pytest.raises(ValidationError, match="16 characters"):
        settings(grafana_webhook_secret=SecretStr("short"))
    with pytest.raises(ValidationError, match="at least 30"):
        settings(grafana_poll_seconds=5)
    assert settings(grafana_poll_seconds=0).grafana_poll_seconds == 0


# --- the webhook (database) ------------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_the_webhook_is_off_without_a_secret(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "grafana_webhook_secret", None)
    response = client.post(URL, json=notification(alert()), headers=AUTH)
    assert response.status_code == 404
    assert "GRAFANA_WEBHOOK_SECRET" in response.json()["detail"]


@pytest.mark.usefixtures("require_database", "webhook_on")
@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong-secret-0000000000"}, {"Authorization": SECRET}],
)
def test_a_wrong_secret_is_refused(client, db_session, headers):
    response = client.post(URL, json=notification(alert()), headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert IncidentRepository(db_session).find_open_trigger("grafana", "fp-pay-001") is None


@pytest.mark.usefixtures("require_database", "webhook_on")
def test_firing_creates_one_incident_and_repeats_do_not_duplicate(client, db_session):
    first = client.post(URL, json=notification(alert()), headers=AUTH)
    assert first.status_code == 200
    [created] = first.json()["outcomes"]
    assert created["outcome"] == "created" and created["external_ref"].startswith("INC-")

    incident = client.get(f"/api/incidents/{created['incident_id']}").json()
    assert incident["status"] == "New" and incident["priority"] == "P1"
    assert incident["affected_system"] == "Payment gateway"
    assert incident["trigger_source"] == "grafana" and incident["trigger_state"] == "firing"
    assert incident["started_at"].startswith("2026-12-01T09:58")

    again = client.post(URL, json=notification(alert()), headers=AUTH).json()
    assert again["outcomes"][0]["outcome"] == "unchanged"
    assert again["outcomes"][0]["incident_id"] == created["incident_id"]
    count = db_session.scalars(select(Incident).where(Incident.trigger_key == "fp-pay-001")).all()
    assert len(count) == 1

    events = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.entity_type == "incident")
        .where(AuditEvent.entity_id == str(created["incident_id"]))
        .order_by(AuditEvent.id)
    ).all()
    assert [(e.action, e.actor) for e in events] == [("incident.created", "grafana")]
    assert "fp-pay-001" in (events[0].note or "")


@pytest.mark.usefixtures("require_database", "webhook_on")
def test_resolved_is_noted_but_the_status_stays(client, db_session):
    created = client.post(URL, json=notification(alert()), headers=AUTH).json()["outcomes"][0]
    resolved = client.post(URL, json=notification(alert("resolved")), headers=AUTH).json()
    assert resolved["outcomes"][0]["outcome"] == "updated"
    incident = client.get(f"/api/incidents/{created['incident_id']}").json()
    assert incident["trigger_state"] == "resolved" and incident["status"] == "New"

    refired = client.post(URL, json=notification(alert()), headers=AUTH).json()
    assert refired["outcomes"][0]["outcome"] == "updated"  # firing again, same incident

    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.action == "incident.trigger_updated")
        .where(AuditEvent.entity_id == str(created["incident_id"]))
        .order_by(AuditEvent.id)
    ).first()
    assert event is not None and event.after == {"trigger_state": "resolved"}
    assert "engineer" in (event.note or "")

    unknown = client.post(
        URL, json=notification(alert("resolved", fingerprint="fp-never")), headers=AUTH
    ).json()
    assert unknown["outcomes"][0]["outcome"] == "ignored"


@pytest.mark.usefixtures("require_database", "webhook_on")
def test_a_closed_incident_lets_the_alert_open_a_new_one(client):
    first = client.post(URL, json=notification(alert()), headers=AUTH).json()["outcomes"][0]
    assert (
        client.patch(f"/api/incidents/{first['incident_id']}", json={"status": "Closed"})
    ).status_code == 200
    second = client.post(URL, json=notification(alert()), headers=AUTH).json()["outcomes"][0]
    assert second["outcome"] == "created" and second["incident_id"] != first["incident_id"]


@pytest.mark.usefixtures("require_database")
def test_two_notifications_at_once_still_make_one_incident(db_session, monkeypatch):
    [notice] = AlertParser(settings()).from_webhook(notification(alert(fingerprint="fp-race")))
    service = AlertTriggerService(db_session)
    assert service.receive([notice])[0].outcome == "created"

    # The second one doesn't see the first (as if both looked at the same moment).
    real_find = IncidentRepository.find_open_trigger
    calls = []

    def blind_once(self, source, key):
        calls.append(key)
        return None if len(calls) == 1 else real_find(self, source, key)

    monkeypatch.setattr(IncidentRepository, "find_open_trigger", blind_once)
    outcome = service.receive([notice])[0]
    assert outcome.outcome == "unchanged"  # the unique index refused the duplicate
    assert len(calls) == 2


# --- polling ------------------------------------------------------------------------------


class FakeGrafana:
    def __init__(self) -> None:
        self.sent: list[HttpRequest] = []

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.sent.append(request)
        firing = {**alert(fingerprint="fp-polled"), "status": {"state": "active"}}
        silenced = {**alert(fingerprint="fp-quiet"), "status": {"state": "suppressed"}}
        return HttpResponse(200, json.dumps([firing, silenced]).encode())


@pytest.mark.usefixtures("require_database")
def test_polling_opens_incidents_for_firing_alerts(db_session):
    fake = FakeGrafana()
    real = settings(
        grafana_adapter="real",
        grafana_url="http://grafana.example:3000",
        grafana_token=SecretStr("glsa_poll_token"),
    )
    [outcome] = poll_grafana(db_session, real, fake)
    assert outcome.outcome == "created"
    assert fake.sent[0].method == "GET"
    assert "/api/alertmanager/grafana/api/v2/alerts?active=true" in fake.sent[0].url
    assert poll_grafana(db_session, real, fake)[0].outcome == "unchanged"

    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.entity_id == str(outcome.incident_id))
    ).first()
    assert event is not None and event.actor == "grafana-poller"

    # The mock adapter has no alerts to poll: nothing happens.
    assert poll_grafana(db_session, settings(grafana_adapter="mock")) == []


def test_the_worker_polls_only_when_set_and_due(monkeypatch):
    from app.jobs import worker as worker_module

    calls = []
    monkeypatch.setattr(
        "app.services.alert_trigger_service.poll_grafana", lambda session: calls.append(1) or []
    )

    class Session:
        def __enter__(self):
            return None

        def __exit__(self, *args):
            return False

    worker = worker_module.Worker(session_factory=Session, poll_seconds=1)
    worker.alert_poll_seconds = 0
    worker.poll_alerts()
    assert calls == []  # off by default

    worker.alert_poll_seconds = 60
    worker.poll_alerts()
    worker.poll_alerts()  # not due yet
    assert calls == [1]


@pytest.mark.usefixtures("require_database")
def test_a_start_in_the_future_becomes_now(db_session):
    raw = alert(fingerprint="fp-future")
    raw["startsAt"] = "2099-01-01T00:00:00Z"
    [notice] = AlertParser(settings()).from_webhook(notification(raw))
    outcome = AlertTriggerService(db_session).receive([notice])[0]
    incident = db_session.get(Incident, outcome.incident_id)
    assert incident is not None and incident.started_at is not None
    assert incident.started_at.year < 2099 and incident.detected_at >= incident.started_at
