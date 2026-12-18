"""The mock CRM's fictional customers, orders and payment transactions (OPS-81).

Everything here is made up. The records deliberately include personal fields
(name, email, phone, card number) so the tests can prove they never leave
the adapter: answers carry only the CRM_FIELDS allowlist, and the redactor
runs on what is left.

Two stories match the sample data:
- the 20 test orders in INC-10017's notification-service logs
  (duplicate confirmation emails, 2026-11-10);
- card payments that timed out at the tills during the 2026-11-28 payment
  gateway incident (INC-10025 and the demo incidents), ORD-5530001 to
  ORD-5530008, with their failed transactions.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class Customer:
    id: str
    name: str
    email: str
    phone: str
    segment: str
    tier: str
    region: str
    account_status: str
    customer_since: str


@dataclass(frozen=True)
class Order:
    id: str
    customer_id: str
    created_at: datetime
    channel: str
    store: str
    status: str
    total: float
    currency: str
    shipping_address: str


@dataclass(frozen=True)
class Transaction:
    id: str
    order_id: str
    time: datetime
    amount: float
    currency: str
    method: str
    status: str
    failure_reason: str
    card_number: str


CUSTOMERS = (
    Customer("CUST-1001", "Asha Verma", "asha.verma@example.com", "+91 98765 01001",
             "retail", "gold", "west", "active", "2019-04-12"),
    Customer("CUST-1002", "Rohan Mehta", "rohan.mehta@example.com", "+91 98765 01002",
             "retail", "silver", "north", "active", "2021-08-30"),
    Customer("CUST-1003", "Leela Nair", "leela.nair@example.com", "+91 98765 01003",
             "retail", "standard", "south", "active", "2023-01-05"),
    Customer("CUST-1004", "Kabir Singh", "kabir.singh@example.com", "+91 98765 01004",
             "business", "platinum", "west", "active", "2017-11-20"),
    Customer("CUST-1005", "Meera Iyer", "meera.iyer50@example.com", "+91 98765 01005",
             "retail", "standard", "south", "test-account", "2026-10-01"),
    Customer("CUST-1006", "Dev Patel", "dev.patel@example.com", "+91 98765 01006",
             "retail", "gold", "east", "active", "2020-06-18"),
)  # fmt: skip

_TILLS_START = datetime(2026, 11, 28, 10, 3, tzinfo=UTC)
_TEST_START = datetime(2026, 11, 10, 10, 0, tzinfo=UTC)
# The order numbers in INC-10017's notification-service logs (test environment).
_TEST_ORDERS = (
    "ORD-4211695", "ORD-1052119", "ORD-1378909", "ORD-1629372", "ORD-1860884",
    "ORD-2575128", "ORD-2633085", "ORD-3255724", "ORD-3638886", "ORD-3990580",
    "ORD-4436869", "ORD-5111656", "ORD-6024558", "ORD-6568773", "ORD-6813310",
    "ORD-7418804", "ORD-7497378", "ORD-7522540", "ORD-8518841", "ORD-9867673",
)  # fmt: skip
_STORES = ("Store 112 Pune", "Store 087 Mumbai", "Store 045 Bengaluru", "Store 131 Delhi")


def _orders() -> tuple[Order, ...]:
    orders = [
        Order(
            ref,
            "CUST-1005",
            _TEST_START + timedelta(minutes=2 * i),
            "web",
            "online (test)",
            "confirmed",
            round(450 + 37.5 * i, 2),
            "INR",
            "12 Test Lane, Pune",
        )
        for i, ref in enumerate(_TEST_ORDERS)
    ]
    buyers = ("CUST-1001", "CUST-1002", "CUST-1003", "CUST-1004", "CUST-1006")
    for i in range(8):
        orders.append(
            Order(
                f"ORD-553000{i + 1}",
                buyers[i % len(buyers)],
                _TILLS_START + timedelta(minutes=4 * i),
                "pos",
                _STORES[i % len(_STORES)],
                "payment_failed" if i < 6 else "paid",
                round(1200 + 315.25 * i, 2),
                "INR",
                f"{20 + i} Market Road",
            )
        )
    return tuple(orders)


def _transactions(orders: tuple[Order, ...]) -> tuple[Transaction, ...]:
    found = []
    for order in orders:
        if order.channel == "web":
            found.append(
                Transaction(
                    f"TXN-{order.id[4:]}-1",
                    order.id,
                    order.created_at,
                    order.total,
                    order.currency,
                    "upi",
                    "succeeded",
                    "",
                    "",
                )  # fmt: skip
            )
            continue
        attempts = 2 if order.status == "payment_failed" else 1
        for attempt in range(attempts):
            failed = order.status == "payment_failed" or attempt < attempts - 1
            found.append(
                Transaction(
                    f"TXN-{order.id[4:]}-{attempt + 1}",
                    order.id,
                    order.created_at + timedelta(seconds=40 * attempt),
                    order.total,
                    order.currency,
                    "card",
                    "failed" if failed else "succeeded",
                    "payment gateway timeout after 30 s" if failed else "",
                    "4111 1111 1111 1111",
                )
            )
    return tuple(found)


ORDERS = _orders()
TRANSACTIONS = _transactions(ORDERS)
