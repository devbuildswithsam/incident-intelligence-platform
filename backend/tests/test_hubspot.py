"""The HubSpot CRM adapter and its seed script (OPS-82), against a fake HubSpot.

No test talks to HubSpot. The fake answers like CRM API v3 and, like a real
account might, includes personal properties the adapter never asked for: the
tests prove they don't come out.
"""

import json
from urllib.parse import parse_qs, urlparse

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.adapters import registry
from app.integrations.adapters.crm.hubspot import HubSpotAdapter
from app.integrations.http import HttpRequest, HttpResponse, IntegrationError
from mock_servers.hubspot_seed import seed

TOKEN = "pat-eu1-test-token-0000"
PERSONAL = ["Kabir", "kabir@example.com", "+91 98765 01004", "12 Market Road"]

DEAL = {
    "id": "9001",
    "properties": {
        "dealname": "ORD-5530001",
        "dealstage": "closedlost",
        "amount": "1200.0",
        "createdate": "2026-11-28T10:03:00Z",
        "pipeline": "default",
        "closed_lost_reason": "payment gateway timeout after 30 s",
        "hubspot_owner_email": "kabir@example.com",  # never asked for
    },
    "associations": {"companies": {"results": [{"id": "501", "type": "deal_to_company"}]}},
}
COMPANY = {
    "id": "501",
    "properties": {
        "name": "CUST-1004",
        "industry": "RETAIL",
        "state": "west",
        "lifecyclestage": "customer",
        "createdate": "2017-11-20T09:00:00Z",
        "phone": "+91 98765 01004",  # never asked for
        "address": "12 Market Road",
    },
    "associations": {
        "contacts": {"results": [{"id": "71"}, {"id": "72"}]},
        "deals": {"results": [{"id": "9001"}, {"id": "9002"}]},
    },
}
OLDER_DEAL = {
    "id": "9002",
    "properties": {"dealname": "ORD-5530004", "dealstage": "closedwon", "amount": "99.5",
                   "createdate": "2026-10-01T08:00:00Z"},
}  # fmt: skip


class FakeHubSpot:
    def __init__(self, existing: bool = True) -> None:
        self.sent: list[HttpRequest] = []
        self.existing = existing
        self.created = 0

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.sent.append(request)
        url = urlparse(request.url)
        path = url.path
        body = json.loads(request.body) if request.body else None
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return HttpResponse(401, b'{"message": "Authentication credentials not found."}')
        if path.endswith("/search"):
            value = body["filterGroups"][0]["filters"][0]["value"]
            records = {"ORD-5530001": DEAL, "CUST-1004": COMPANY}
            near = {"ORD-5530009": {"id": "1", "properties": {"dealname": "ORD-55300090"}}}
            found = records.get(value) or near.get(value)
            results = [found] if found and self.existing else []
            return _json({"total": len(results), "results": results})
        if request.method == "POST" and path in (
            "/crm/v3/objects/companies",
            "/crm/v3/objects/deals",
        ):
            self.created += 1
            return _json({"id": str(1000 + self.created), "properties": body["properties"]}, 201)
        if request.method == "PUT" and "/associations/default/" in path:
            return _json({"status": "COMPLETE"})
        if path == "/crm/v3/objects/deals/9001":
            return _json(DEAL)
        if path == "/crm/v3/objects/deals/9002":
            return _json(OLDER_DEAL)
        if path == "/crm/v3/objects/companies/501":
            return _json(COMPANY)
        if path == "/crm/v3/objects/companies":
            return _json({"results": []})
        return HttpResponse(404, b'{"message": "not found"}')


def _json(body: object, status: int = 200) -> HttpResponse:
    return HttpResponse(status, json.dumps(body).encode())


def settings(**extra) -> Settings:
    values = {"crm_adapter": "real", "hubspot_token": SecretStr(TOKEN)}
    return Settings(_env_file=None, **{**values, **extra})


def leaks(text: str) -> list[str]:
    return [item for item in PERSONAL if item in text]


# --- the adapter --------------------------------------------------------------------------


def test_an_order_is_a_deal_with_its_company():
    fake = FakeHubSpot()
    answer = HubSpotAdapter(settings(), fake).read("lookup_order", {"order_id": "ORD-5530001"})

    assert answer == {
        "order": {
            "id": "ORD-5530001",
            "status": "closedlost",
            "total": 1200.0,
            "created_at": "2026-11-28T10:03:00Z",
            "channel": "default",
            "failure_reason": "payment gateway timeout after 30 s",
        },
        "transactions": [],
        "customer": {
            "id": "CUST-1004",
            "segment": "RETAIL",
            "region": "west",
            "account_status": "customer",
            "customer_since": "2017-11-20",
        },
    }
    search = fake.sent[0]
    assert search.method == "POST" and search.url.endswith("/crm/v3/objects/deals/search")
    assert json.loads(search.body or b"")["filterGroups"] == [
        {"filters": [{"propertyName": "dealname", "operator": "EQ", "value": "ORD-5530001"}]}
    ]
    assert all(r.headers["Authorization"] == f"Bearer {TOKEN}" for r in fake.sent)
    assert all(TOKEN not in r.url for r in fake.sent)
    assert all(r.method in ("GET", "POST") for r in fake.sent)
    asked = " ".join(
        parse_qs(urlparse(r.url).query).get("properties", [""])[0] for r in fake.sent
    ) + json.dumps([json.loads(r.body)["properties"] for r in fake.sent if r.body])
    for personal in ("email", "phone", "firstname", "lastname", "address"):
        assert personal not in asked  # never even requested
    assert leaks(json.dumps(answer)) == []


def test_a_customer_is_a_company_with_counts_only_for_contacts():
    answer = HubSpotAdapter(settings(), FakeHubSpot()).read(
        "lookup_customer", {"customer_id": "CUST-1004"}
    )
    assert answer["customer"]["id"] == "CUST-1004"
    assert answer["order_count"] == 2 and answer["contact_count"] == 2
    assert [o["id"] for o in answer["recent_orders"]] == ["ORD-5530001", "ORD-5530004"]
    assert leaks(json.dumps(answer)) == []


def test_only_exact_matches_count_and_errors_are_clear():
    adapter = HubSpotAdapter(settings(), FakeHubSpot())
    with pytest.raises(IntegrationError, match="No deal ORD-5530009 in HubSpot"):
        adapter.read("lookup_order", {"order_id": "ORD-5530009"})  # HubSpot found ORD-55300090
    with pytest.raises(IntegrationError, match="reference"):
        adapter.read("lookup_order", {"order_id": "anything*"})

    wrong = HubSpotAdapter(settings(hubspot_token=SecretStr("pat-wrong")), FakeHubSpot())
    with pytest.raises(IntegrationError, match="HTTP 401") as error:
        wrong.check()
    assert "pat-wrong" not in str(error.value)
    assert "Connected to HubSpot" in adapter.check()


def test_custom_properties_and_the_allowlist():
    narrow = settings(crm_fields=["id", "status"], hubspot_order_property="dealname")
    answer = HubSpotAdapter(narrow, FakeHubSpot()).read("lookup_order", {"order_id": "ORD-5530001"})
    assert answer["order"] == {"id": "ORD-5530001", "status": "closedlost"}
    assert answer["customer"] == {"id": "CUST-1004"}
    with pytest.raises(ValueError):
        settings(hubspot_order_property="dealname; drop")


def test_registry():
    assert isinstance(registry.get_adapter("crm", settings(), FakeHubSpot()), HubSpotAdapter)
    assert registry.get_adapter("crm", settings(hubspot_token=None)) is None  # not configured


# --- the seed script (the owner runs it) --------------------------------------------------


def test_the_seed_is_fictional_and_has_no_people():
    for company in seed.companies():
        assert company["name"].startswith("CUST-")
        assert not {"email", "phone", "firstname", "lastname", "address"} & set(company)
    deals = seed.deals()
    assert [d["dealname"] for d, _ in deals][:2] == ["ORD-5530001", "ORD-5530002"]
    failed = next(d for d, _ in deals if d["dealstage"] == "closedlost")
    assert failed["closed_lost_reason"] == "payment gateway timeout after 30 s"


def test_a_dry_run_only_searches():
    fake = FakeHubSpot(existing=False)
    lines = seed.Seeder(TOKEN, fake, "http://hubspot.test").run(apply=False)
    assert all(r.url.endswith("/search") for r in fake.sent)
    assert fake.created == 0 and "would create" in lines[0]


def test_apply_creates_and_associates_then_reruns_without_duplicates():
    fake = FakeHubSpot(existing=False)
    seed.Seeder(TOKEN, fake, "http://hubspot.test").run(apply=True)
    assert fake.created == len(seed.companies()) + len(seed.deals())
    links = [r for r in fake.sent if r.method == "PUT"]
    assert len(links) == len(seed.deals())
    assert "/crm/v4/objects/deals/" in links[0].url and "/companies/" in links[0].url

    again = FakeHubSpot(existing=True)  # now ORD-5530001 and CUST-1004 exist
    seed.Seeder(TOKEN, again, "http://hubspot.test").run(apply=True)
    assert again.created == len(seed.companies()) + len(seed.deals()) - 2


def test_the_seed_needs_its_own_token(monkeypatch, capsys):
    monkeypatch.delenv("HUBSPOT_SEED_TOKEN", raising=False)
    assert seed.main([]) == 2
    assert "HUBSPOT_SEED_TOKEN" in capsys.readouterr().out
