"""The real CRM adapter: HubSpot's free CRM (OPS-82), CRM API v3.

A private app token (HUBSPOT_TOKEN, sent as a Bearer header) with **read**
scopes only: crm.objects.companies.read, crm.objects.deals.read and
crm.objects.contacts.read.

How Incident Intelligence's customer/order context maps onto HubSpot's objects:
- an **order** is a *deal* whose HUBSPOT_ORDER_PROPERTY (default `dealname`)
  equals the reference ("ORD-5530001"). Status = deal stage, total = amount,
  failure reason = closed-lost reason;
- a **customer** is a *company* whose HUBSPOT_CUSTOMER_PROPERTY (default
  `name`) equals the reference ("CUST-1004"). Segment = industry, region =
  state or country, account status = lifecycle stage;
- **contacts** are people: only how many a company has is read, never a
  contact's own properties.

Minimisation works twice: the adapter asks HubSpot only for the properties it
maps (never names, emails or phones of people), and the mapped answer still
goes through CRM_FIELDS (common.minimise). Lookups are exact matches on a
reference: `POST /crm/v3/objects/{type}/search` (a read, even though it is a
POST) with one EQ filter.
"""

from typing import Any
from urllib.parse import quote

from app.core.config import Settings
from app.integrations.adapters.base import IncidentFacts, Read
from app.integrations.adapters.crm import common
from app.integrations.http import IntegrationError, Transport, request_json

DEAL_PROPERTIES = (
    "dealstage",
    "amount",
    "deal_currency_code",
    "createdate",
    "closedate",
    "pipeline",
    "closed_lost_reason",
)
COMPANY_PROPERTIES = ("industry", "state", "country", "lifecyclestage", "createdate", "type")


class HubSpotAdapter:
    name = "crm"
    mode = "real"
    operations = common.OPERATIONS

    def __init__(self, settings: Settings, transport: Transport) -> None:
        assert settings.hubspot_token
        self.settings = settings
        self.base = settings.hubspot_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {settings.hubspot_token.get_secret_value()}"}
        self.order_property = settings.hubspot_order_property
        self.customer_property = settings.hubspot_customer_property
        self.allowed = common.allowed_fields(settings)
        self.timeout = settings.integration_timeout_seconds
        self.transport = transport

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return request_json(
            self.transport,
            "GET",
            f"{self.base}{path}",
            headers=self.headers,
            params=params,
            timeout=self.timeout,
        )

    def _search(self, kind: str, prop: str, value: str, properties: tuple[str, ...]) -> Any:
        return request_json(
            self.transport,
            "POST",
            f"{self.base}/crm/v3/objects/{kind}/search",
            headers=self.headers,
            json_body={
                "filterGroups": [
                    {"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}
                ],
                "properties": [prop, *properties],
                "limit": 2,
            },
            timeout=self.timeout,
        )

    def _find(self, kind: str, prop: str, value: str, properties: tuple[str, ...]) -> dict:
        results = (self._search(kind, prop, value, properties) or {}).get("results") or []
        exact = [r for r in results if (r.get("properties") or {}).get(prop) == value]
        if not exact:
            raise IntegrationError(f"No {kind[:-1]} {value} in HubSpot.")
        return exact[0]

    def _object(self, kind: str, object_id: str, properties: tuple[str, ...], with_: str) -> dict:
        params = {"properties": ",".join(properties)}
        if with_:
            params["associations"] = with_
        return self._get(f"/crm/v3/objects/{kind}/{quote(str(object_id))}", params) or {}

    @staticmethod
    def _associated(record: dict[str, Any], kind: str) -> list[str]:
        found = ((record.get("associations") or {}).get(kind) or {}).get("results") or []
        return list(dict.fromkeys(str(item.get("id")) for item in found if item.get("id")))

    # --- the interface -----------------------------------------------------------------

    def check(self) -> str:
        self._get("/crm/v3/objects/companies", {"limit": 1, "properties": "industry"})
        return "Connected to HubSpot (companies and deals readable)"

    def investigation_reads(self, facts: IncidentFacts) -> list[Read]:
        return common.plan_investigation_reads(facts, self.settings)

    def read(self, operation: str, arguments: dict[str, Any]) -> Any:
        if operation == "lookup_order":
            ref = common.reference(arguments, "order_id", self.settings.crm_order_pattern)
            return self.order(ref)
        if operation == "lookup_customer":
            ref = common.reference(arguments, "customer_id", self.settings.crm_customer_pattern)
            return self.customer(ref)
        raise IntegrationError(f"Unknown operation {operation!r}")

    # --- mapping -----------------------------------------------------------------------

    def _order(self, deal: dict[str, Any]) -> dict[str, Any]:
        p = deal.get("properties") or {}
        return common.minimise(
            {
                "id": p.get(self.order_property),
                "status": p.get("dealstage"),
                "total": _number(p.get("amount")),
                "currency": p.get("deal_currency_code"),
                "created_at": p.get("createdate"),
                "channel": p.get("pipeline"),
                "failure_reason": p.get("closed_lost_reason"),
            },
            self.allowed,
        )

    def _customer(self, company: dict[str, Any], ref: str | None = None) -> dict[str, Any]:
        p = company.get("properties") or {}
        return common.minimise(
            {
                "id": ref or p.get(self.customer_property),
                "segment": p.get("industry") or p.get("type"),
                "region": p.get("state") or p.get("country"),
                "account_status": p.get("lifecyclestage"),
                "customer_since": (p.get("createdate") or "")[:10],
            },
            self.allowed,
        )

    def order(self, ref: str) -> dict[str, Any]:
        found = self._find("deals", self.order_property, ref, DEAL_PROPERTIES)
        deal = self._object(
            "deals", found["id"], (self.order_property, *DEAL_PROPERTIES), "companies"
        )
        answer: dict[str, Any] = {"order": self._order(deal or found), "transactions": []}
        companies = self._associated(deal, "companies")
        if companies:
            company = self._object(
                "companies", companies[0], (self.customer_property, *COMPANY_PROPERTIES), "contacts"
            )
            answer["customer"] = self._customer(company)
        return answer

    def customer(self, ref: str) -> dict[str, Any]:
        found = self._find("companies", self.customer_property, ref, COMPANY_PROPERTIES)
        company = self._object(
            "companies",
            found["id"],
            (self.customer_property, *COMPANY_PROPERTIES),
            "deals,contacts",
        )
        deal_ids = self._associated(company, "deals")
        recent = [
            self._order(self._object("deals", deal_id, (self.order_property, *DEAL_PROPERTIES), ""))
            for deal_id in deal_ids[: common.MAX_ORDERS]
        ]
        recent.sort(key=lambda order: str(order.get("created_at") or ""), reverse=True)
        return {
            "customer": self._customer(company or found, ref),
            "order_count": len(deal_ids),
            "contact_count": len(self._associated(company, "contacts")),
            "recent_orders": recent,
        }


def _number(value: Any) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None
