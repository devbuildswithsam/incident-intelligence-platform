"""The mock CRM adapter (OPS-81): fictional customers, orders and payments,
no account, no network. Its answers have the same shape as HubSpot's
(OPS-82) and pass through the same minimisation."""

from dataclasses import asdict
from typing import Any

from app.core.config import Settings
from app.integrations.adapters.base import IncidentFacts, Read
from app.integrations.adapters.crm import common, data
from app.integrations.http import IntegrationError, Transport


def _record(item: Any) -> dict[str, Any]:
    values = asdict(item)
    for key in ("created_at", "time"):
        if key in values:
            values[key] = values[key].isoformat().replace("+00:00", "Z")
    return values


class MockCrmAdapter:
    name = "crm"
    mode = "mock"
    operations = common.OPERATIONS

    def __init__(self, settings: Settings, transport: Transport | None = None) -> None:
        self.settings = settings
        self.allowed = common.allowed_fields(settings)

    def check(self) -> str:
        return f"Mock CRM: {len(data.CUSTOMERS)} fictional customers, {len(data.ORDERS)} orders"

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

    def _minimal(self, item: Any) -> dict[str, Any]:
        return common.minimise(_record(item), self.allowed)

    def order(self, ref: str) -> dict[str, Any]:
        order = next((o for o in data.ORDERS if o.id == ref), None)
        if order is None:
            raise IntegrationError(f"No order {ref} in the CRM (mock).")
        customer = next(c for c in data.CUSTOMERS if c.id == order.customer_id)
        payments = [t for t in data.TRANSACTIONS if t.order_id == ref]
        return {
            "order": self._minimal(order),
            "customer": self._minimal(customer),
            "transactions": [self._minimal(t) for t in payments[: common.MAX_TRANSACTIONS]],
        }

    def customer(self, ref: str) -> dict[str, Any]:
        customer = next((c for c in data.CUSTOMERS if c.id == ref), None)
        if customer is None:
            raise IntegrationError(f"No customer {ref} in the CRM (mock).")
        orders = sorted(
            (o for o in data.ORDERS if o.customer_id == ref),
            key=lambda o: o.created_at,
            reverse=True,
        )
        return {
            "customer": self._minimal(customer),
            "order_count": len(orders),
            "recent_orders": [self._minimal(o) for o in orders[: common.MAX_ORDERS]],
        }
