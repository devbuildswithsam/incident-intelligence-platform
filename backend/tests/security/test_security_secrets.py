"""Security: secrets never leave the process (OPS-89).

Every secret setting gets a fake, easy-to-spot value. Then we look everywhere
a secret could escape: the settings' printed form, the status endpoints the
UI shows, error answers, the audit log and the application log. None of the
values may appear in any of them.
"""

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.audit_event import AuditEvent

pytestmark = pytest.mark.usefixtures("require_database")

# Fictional values, unique enough that finding one anywhere means a leak.
SECRETS = {
    "POSTGRES_PASSWORD": "pg-pass-LEAKCHECK-01",
    "FIRST_ADMIN_PASSWORD": "admin-pass-LEAKCHECK-02",
    "GROQ_API_KEY": "groq-key-LEAKCHECK-03",
    "GOOGLE_API_KEY": "google-key-LEAKCHECK-10",
    "LANGSMITH_API_KEY": "langsmith-key-LEAKCHECK-11",
    "EMBEDDING_API_KEY": "embed-key-LEAKCHECK-04",
    "JIRA_API_TOKEN": "jira-token-LEAKCHECK-05",
    "GRAFANA_TOKEN": "grafana-token-LEAKCHECK-06",
    "GRAFANA_WEBHOOK_SECRET": "webhook-secret-LEAKCHECK-07",
    "HUBSPOT_TOKEN": "hubspot-token-LEAKCHECK-08",
}
DB_PASSWORD = "db-url-pass-LEAKCHECK-09"
ALL_VALUES = [*SECRETS.values(), DB_PASSWORD]


def leaked(text: str) -> list[str]:
    return [value for value in ALL_VALUES if value in text]


@pytest.fixture
def secret_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every secret set, the integrations in "real" mode against a closed port."""
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    environment = {
        "JIRA_ADAPTER": "real",
        "JIRA_URL": "http://127.0.0.1:9",
        "JIRA_EMAIL": "ops-bot@example.com",
        "JIRA_PROJECTS": '["OPSDEMO"]',
        "GRAFANA_ADAPTER": "real",
        "GRAFANA_URL": "http://127.0.0.1:9",
        "CRM_ADAPTER": "real",
        "HUBSPOT_URL": "http://127.0.0.1:9",
        "INTEGRATION_TIMEOUT_SECONDS": "1",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()  # monkeypatch restores the environment afterwards


def test_printed_settings_hide_every_secret(secret_env, monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", f"postgresql://incident_intel:{DB_PASSWORD}@db:5432/incident_intel"
    )
    settings = Settings()
    assert leaked(repr(settings)) == []
    assert leaked(str(settings)) == []
    # The JSON form (what a debug endpoint would show) hides them too.
    assert leaked(settings.model_dump_json()) == []
    # The SQLAlchemy URL prints with the password masked...
    assert leaked(str(settings.sqlalchemy_database_url)) == []
    assert leaked(repr(settings.sqlalchemy_database_url)) == []
    # ...but the real value is still there for the connection itself.
    assert settings.sqlalchemy_database_url.password == DB_PASSWORD


def test_status_endpoints_hide_every_secret(secret_env, client: TestClient):
    for path in ("/api/health", "/api/integrations", "/api/mcp/servers", "/api/auth/me"):
        response = client.get(path)
        assert response.status_code == 200, (path, response.text)
        assert leaked(response.text) == [], path


def test_failed_integration_calls_hide_every_secret(
    secret_env, client: TestClient, db_session: Session, caplog
):
    caplog.set_level(logging.DEBUG)
    calls = [
        ("jira", "get_issue", {"key": "OPSDEMO-1"}),
        ("grafana", "alerts", {"service": "payments"}),
        ("crm", "lookup_order", {"order_id": "ORD-12345"}),
    ]
    for system, operation, arguments in calls:
        response = client.post(
            f"/api/integrations/{system}/calls",
            json={"operation": operation, "arguments": arguments},
        )
        # It really tried (status "failed": nothing answers on that port).
        assert response.status_code == 200, (system, response.text)
        assert response.json()["status"] == "failed", (system, response.text)
        assert leaked(response.text) == [], (system, response.text)

    assert leaked(caplog.text) == []
    events = db_session.scalars(select(AuditEvent)).all()
    assert leaked(json.dumps([[e.before, e.after, e.action] for e in events], default=str)) == []


def test_a_wrong_webhook_secret_is_not_echoed(secret_env, client: TestClient, caplog):
    caplog.set_level(logging.DEBUG)
    response = client.post(
        "/api/integrations/grafana/webhook",
        json={"alerts": []},
        headers={"Authorization": "Bearer wrong-secret"},
    )
    assert response.status_code == 401
    assert leaked(response.text) == [] and leaked(caplog.text) == []


ENV_EXAMPLE = Path(__file__).resolve().parents[3] / ".env.example"


@pytest.mark.skipif(not ENV_EXAMPLE.exists(), reason=".env.example not in this checkout")
def test_the_committed_env_example_has_no_secret_values():
    secret_names = {name.lower() for name in SECRETS} | {"database_url"}
    for field, info in Settings.model_fields.items():
        if "SecretStr" in str(info.annotation):
            secret_names.add(field)
    assigned = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep and not name.startswith("#"):
            assigned[name.strip().lower()] = value.strip()
    for name in secret_names:
        assert assigned.get(name, "") == "", f"{name.upper()} has a value in .env.example"
