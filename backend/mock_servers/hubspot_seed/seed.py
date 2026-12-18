"""Fill YOUR free HubSpot account with OpsPilot's fictional CRM records (OPS-82).

Run by the account's owner, never by OpsPilot itself:

    cd backend
    $env:HUBSPOT_SEED_TOKEN = "<a private app token with write scopes>"
    uv run python -m mock_servers.hubspot_seed.seed            # dry run: shows the plan
    uv run python -m mock_servers.hubspot_seed.seed --apply    # creates the records

Use a **separate** private app for seeding, with crm.objects.companies.write
and crm.objects.deals.write. OpsPilot's own HUBSPOT_TOKEN keeps read scopes
only. Delete the seeding app afterwards if you like.

What it creates (all fictional, from the mock CRM's data):
- one *company* per fictional customer, named by its reference ("CUST-1001"),
  with region and lifecycle stage. No people, no contact details;
- one *deal* per order of the 2026-11-28 tills incident ("ORD-5530001" ...)
  and a few test orders, in the default pipeline: failed payments as *closed
  lost* (with the failure reason), paid ones as *closed won*;
- an association from each deal to its company.

It is safe to run again: records that already exist (same name) are kept,
not duplicated.
"""

import argparse
import os
import sys
from typing import Any

from app.integrations.adapters.crm import data
from app.integrations.http import Transport, request_json, urllib_transport

API = "https://api.hubapi.com"
TEST_ORDERS = 3  # of INC-10017's 20 test orders, the first few


def companies() -> list[dict[str, Any]]:
    return [
        {
            "name": customer.id,
            "state": customer.region,
            "industry": "RETAIL",
            "lifecyclestage": "customer",
            "description": (
                f"Fictional OpsPilot demo customer ({customer.segment}, {customer.tier})"
            ),
        }
        for customer in data.CUSTOMERS
    ]


def deals() -> list[tuple[dict[str, Any], str]]:
    """(deal properties, its company's reference)."""
    orders = [o for o in data.ORDERS if o.channel == "pos"]
    orders += [o for o in data.ORDERS if o.channel == "web"][:TEST_ORDERS]
    found = []
    for order in orders:
        failed = order.status == "payment_failed"
        reason = next(
            (
                t.failure_reason
                for t in data.TRANSACTIONS
                if t.order_id == order.id and t.failure_reason
            ),
            "",
        )
        properties = {
            "dealname": order.id,
            "amount": str(order.total),
            "pipeline": "default",
            "dealstage": "closedlost" if failed else "closedwon",
            "closedate": order.created_at.isoformat().replace("+00:00", "Z"),
        }
        if failed and reason:
            properties["closed_lost_reason"] = reason
        found.append((properties, order.customer_id))
    return found


class Seeder:
    def __init__(self, token: str, transport: Transport = urllib_transport, base: str = API):
        self.base = base.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.transport = transport

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return request_json(
            self.transport, method, self.base + path, headers=self.headers, json_body=body
        )

    def find(self, kind: str, prop: str, value: str) -> str | None:
        body = {
            "filterGroups": [
                {"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}
            ],
            "properties": [prop],
            "limit": 1,
        }
        results = (self.call("POST", f"/crm/v3/objects/{kind}/search", body) or {}).get("results")
        return str(results[0]["id"]) if results else None

    def ensure(self, kind: str, prop: str, properties: dict[str, Any], apply: bool) -> str | None:
        existing = self.find(kind, prop, properties[prop])
        if existing or not apply:
            return existing
        created = self.call("POST", f"/crm/v3/objects/{kind}", {"properties": properties})
        return str(created["id"])

    def run(self, apply: bool) -> list[str]:
        lines = []
        company_ids: dict[str, str | None] = {}
        for company in companies():
            company_id = self.ensure("companies", "name", company, apply)
            company_ids[company["name"]] = company_id
            lines.append(f"company {company['name']}: {company_id or 'would create'}")
        for deal, customer in deals():
            deal_id = self.ensure("deals", "dealname", deal, apply)
            company_id = company_ids.get(customer)
            if apply and deal_id and company_id:
                self.call(
                    "PUT",
                    f"/crm/v4/objects/deals/{deal_id}/associations/default/companies/{company_id}",
                )
            lines.append(f"deal {deal['dealname']} -> {customer}: {deal_id or 'would create'}")
        return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="create the records (else a dry run)")
    args = parser.parse_args(argv)
    token = os.environ.get("HUBSPOT_SEED_TOKEN", "").strip()
    if not token:
        print("Set HUBSPOT_SEED_TOKEN (a private app token with write scopes) first.")
        return 2
    for line in Seeder(token).run(args.apply):
        print(line)
    if not args.apply:
        print("Dry run: nothing was created. Add --apply to create the records.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
