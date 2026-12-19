"""What the mock and the real CRM adapter share (OPS-81): operations, which
references an incident has, and data minimisation.

**Minimisation first.** A CRM holds personal data. An answer carries only
the fields in CRM_FIELDS (an allowlist in the settings), and fields that
name or reach a person (NEVER_FIELDS: name, email, phone, address, card
number, ...) are dropped even if someone adds them to the list. What is left
is still redacted by IntegrationService before it is stored or shown to a
model. Every lookup is recorded and audited there too.

**Lookups by reference only.** There is no free-text search: an order or a
customer is looked up by an exact reference that matches CRM_ORDER_PATTERN /
CRM_CUSTOMER_PATTERN (by default ORD-1234567 / CUST-1001). The references
come from the incident's title, description and logs, found by Incident Intelligence's
code, not by the model.
"""

import re
from typing import Any

from app.core.config import Settings
from app.integrations.adapters.base import IncidentFacts, Operation, Read
from app.integrations.http import IntegrationError

OPERATIONS = (
    Operation("lookup_order", "One order by reference: status, totals, its customer and payments"),
    Operation("lookup_customer", "One customer by reference: segment, tier and recent orders"),
)
MAX_TRANSACTIONS = 5
MAX_ORDERS = 5
# Personal fields: never in an answer, whatever CRM_FIELDS says.
NEVER_FIELDS = frozenset(
    {
        "name",
        "first_name",
        "last_name",
        "firstname",
        "lastname",
        "email",
        "phone",
        "mobile",
        "mobilephone",
        "address",
        "shipping_address",
        "billing_address",
        "card_number",
        "iban",
        "date_of_birth",
    }
)


def allowed_fields(settings: Settings) -> frozenset[str]:
    return frozenset(f for f in settings.crm_fields if f.lower() not in NEVER_FIELDS)


def minimise(record: dict[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
    """Only allowed fields with a value."""
    return {k: v for k, v in record.items() if k in allowed and v not in (None, "")}


def _full_match(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9-])(?:{pattern})(?![A-Za-z0-9])")


def find_references(texts: list[str], settings: Settings) -> tuple[list[str], list[str]]:
    """(order references, customer references) in the texts, first seen first,
    each list at most CRM_MAX_REFERENCES long."""
    limit = settings.crm_max_references
    found: dict[str, list[str]] = {"order": [], "customer": []}
    patterns = {
        "order": _full_match(settings.crm_order_pattern),
        "customer": _full_match(settings.crm_customer_pattern),
    }
    for text in texts:
        for kind, pattern in patterns.items():
            for match in pattern.finditer(text or ""):
                ref = match.group(0)
                if ref not in found[kind] and len(found[kind]) < limit:
                    found[kind].append(ref)
    return found["order"], found["customer"]


def reference(arguments: dict[str, Any], key: str, pattern: str) -> str:
    value = str(arguments.get(key) or "").strip()
    if not re.fullmatch(pattern, value):
        raise IntegrationError(f"{key} must be a reference like the CRM's ({pattern}).")
    return value


def plan_investigation_reads(facts: IncidentFacts, settings: Settings) -> list[Read]:
    """Orders first (they bring their customer), then customers not covered yet."""
    reads: list[Read] = [("lookup_order", {"order_id": ref}) for ref in facts.order_refs]
    reads += [("lookup_customer", {"customer_id": ref}) for ref in facts.customer_refs]
    return reads[: settings.crm_max_references]
