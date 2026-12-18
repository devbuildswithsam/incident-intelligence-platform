"""The mock CRM and customer/order context (OPS-81).

The CRM's fictional records carry personal fields on purpose (names, emails,
phones, addresses, a test card number). These tests prove they never leave
the adapter, never get stored, and never reach the model.
"""

import json

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.integrations.adapters import registry
from app.integrations.adapters.base import IncidentFacts
from app.integrations.adapters.crm import common, data
from app.integrations.adapters.crm.mock import MockCrmAdapter
from app.integrations.http import IntegrationError
from app.jobs.types import investigation as investigation_job
from app.models.incident import Incident
from app.services.integration_service import IntegrationService
from tests.test_investigations import scripted, start  # noqa: F401  (fixture)
from tests.test_log_upload import api, upload, upload_dir  # noqa: F401  (fixtures)

PERSONAL = [
    *(c.name for c in data.CUSTOMERS),
    *(c.email for c in data.CUSTOMERS),
    *(c.phone for c in data.CUSTOMERS),
    "Market Road",
    "Test Lane",
    "4111",
]
LOG = (
    b"2026-11-28 10:07:12 ERROR payment-gateway timeout for ORD-5530003 "
    b"customer=kabir.singh@example.com\n"
    b"2026-11-28 10:07:13 WARN  POS retrying card payment\n"
)


def settings(**extra) -> Settings:
    return Settings(_env_file=None, crm_adapter="mock", **extra)


def leaks(text: str) -> list[str]:
    return [item for item in PERSONAL if item in text]


# --- references ------------------------------------------------------------------------


def test_references_are_found_in_order_and_limited():
    orders, customers = common.find_references(
        [
            "Card payment failed for ORD-5530001 (customer CUST-1004).",
            "ORD-5530001 again, ORD-5530002, xORD-5530009, ORD-55300011x, ORD-5530004, ORD-5530005",
        ],
        settings(),
    )
    assert orders == ["ORD-5530001", "ORD-5530002", "ORD-5530004"]  # CRM_MAX_REFERENCES = 3
    assert customers == ["CUST-1004"]


def test_investigation_reads_orders_first_within_the_limit():
    facts = IncidentFacts(
        1, "x", "POS", None, order_refs=("ORD-5530001", "ORD-5530002"), customer_refs=("CUST-1",)
    )
    reads = common.plan_investigation_reads(facts, settings(crm_max_references=2))
    assert reads == [
        ("lookup_order", {"order_id": "ORD-5530001"}),
        ("lookup_order", {"order_id": "ORD-5530002"}),
    ]
    assert common.plan_investigation_reads(IncidentFacts(1, "x", "POS", None), settings()) == []


def test_pattern_settings_are_checked():
    with pytest.raises(ValidationError, match="CRM_ORDER_PATTERN"):
        settings(crm_order_pattern="(ORD|.*)")
    assert settings(crm_order_pattern="ORD-[0-9]{4}|SO-[0-9]{6}").crm_order_pattern


# --- the mock adapter --------------------------------------------------------------------


def test_an_order_comes_back_minimised():
    answer = MockCrmAdapter(settings()).read("lookup_order", {"order_id": "ORD-5530001"})
    assert answer["order"]["status"] == "payment_failed"
    assert answer["order"]["store"] == "Store 112 Pune"
    assert answer["customer"] == {
        "id": "CUST-1001",
        "segment": "retail",
        "tier": "gold",
        "region": "west",
        "account_status": "active",
        "customer_since": "2019-04-12",
    }
    [first, second] = answer["transactions"]
    assert first["failure_reason"] == "payment gateway timeout after 30 s"
    assert "card_number" not in first and "failure_reason" not in {
        k for k, v in second.items() if not v
    }
    assert leaks(json.dumps(answer)) == []


def test_personal_fields_are_dropped_even_when_listed():
    risky = settings(crm_fields=["id", "name", "email", "phone", "shipping_address", "card_number"])
    adapter = MockCrmAdapter(risky)
    answer = adapter.read("lookup_customer", {"customer_id": "CUST-1004"})
    assert answer["customer"] == {"id": "CUST-1004"}
    assert answer["order_count"] == 1
    assert leaks(json.dumps(answer)) == []


def test_lookups_need_exact_references():
    adapter = MockCrmAdapter(settings())
    for bad in ("ORD-1", "ORD-5530001 OR 1=1", "", "%"):
        with pytest.raises(IntegrationError, match="reference"):
            adapter.read("lookup_order", {"order_id": bad})
    with pytest.raises(IntegrationError, match="No order ORD-1234567"):
        adapter.read("lookup_order", {"order_id": "ORD-1234567"})
    with pytest.raises(IntegrationError, match="Unknown operation"):
        adapter.read("search", {})
    assert "6 fictional customers" in adapter.check()


def test_registry():
    assert isinstance(registry.get_adapter("crm", settings()), MockCrmAdapter)
    assert registry.get_adapter("crm", Settings(_env_file=None)) is None  # off by default


# --- with the database --------------------------------------------------------------------


@pytest.fixture
def crm_only(monkeypatch):
    current = get_settings()
    monkeypatch.setattr(current, "crm_adapter", "mock")
    monkeypatch.setattr(current, "jira_adapter", "off")
    monkeypatch.setattr(current, "grafana_adapter", "off")
    monkeypatch.setattr(current, "mcp_servers", [])


def payment_incident(api) -> int:  # noqa: F811
    response = api.post(
        "/api/incidents",
        json={
            "title": "Card payments failing at the tills",
            "priority": "P1",
            "affected_system": "Retail POS application",
            "started_at": "2026-11-28T10:02:00Z",
            "description": "Store 112 reports order ORD-5530001 failed twice; customer CUST-1004.",
        },
    )
    incident_id = response.json()["id"]
    assert upload(api, incident_id, "pos.log", LOG).status_code == 201
    return incident_id


@pytest.mark.usefixtures("require_database", "crm_only")
def test_references_come_from_the_description_and_the_logs(api, db_session):  # noqa: F811
    incident_id = payment_incident(api)
    incident = db_session.get(Incident, incident_id)
    facts = IntegrationService(db_session).incident_facts(incident)
    assert facts.order_refs == ("ORD-5530001", "ORD-5530003")
    assert facts.customer_refs == ("CUST-1004",)


@pytest.mark.usefixtures("require_database", "crm_only")
def test_the_incident_lookup_is_recorded_and_minimised(api):  # noqa: F811
    incident_id = payment_incident(api)
    response = api.post(f"/api/incidents/{incident_id}/integrations/crm")
    assert response.status_code == 200
    calls = response.json()
    assert [(c["tool"], c["arguments"]) for c in calls] == [
        ("lookup_order", {"order_id": "ORD-5530001"}),
        ("lookup_order", {"order_id": "ORD-5530003"}),
        ("lookup_customer", {"customer_id": "CUST-1004"}),
    ]
    assert all(c["status"] == "succeeded" and c["server"] == "crm" for c in calls)
    assert all(c["evidence_id"].startswith("EV-TOOL-") for c in calls)
    assert leaks(json.dumps(calls)) == []


@pytest.mark.usefixtures("require_database", "crm_only")
def test_nothing_personal_reaches_the_model(api, scripted, monkeypatch):  # noqa: F811
    provider = scripted()
    incident_id = payment_incident(api)

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert [c["tool"] for c in body["tool_calls"]] == [
        "lookup_order",
        "lookup_order",
        "lookup_customer",
    ]
    assert body["tool_evidence"]["left_out"] == []  # all three fit the evidence budget
    prompt = "\n".join(m.content for r in provider.requests for m in r.messages)
    assert "payment gateway timeout after 30 s" in prompt  # the context is there
    assert "payment_failed" in prompt
    assert leaks(prompt) == []  # ... and nothing personal
    assert "kabir.singh@example.com" not in prompt  # nor the log's email
    assert investigation_job.make_provider() is provider
