"""Tests for change detection in log messages (OPS-22, widened in OPS-55). No database.

All lines are fictional.
"""

import pytest

from app.preprocessing.changes import CHANGE_KEYWORDS, change_kind, is_change

CHANGES = [
    # deployments and releases (OPS-22)
    ("Deployment 2026.11.28-1 finished", "deployment"),
    ("deployed version 4.2 to prod", "deployment"),
    ("Rolled back checkout-api to the previous image", "deployment"),
    ("Feature flag new-basket switched on for 10% of users", "deployment"),
    # version starts (OPS-55)
    ("Started orders-api 2.4.0 (previous version 2.3.7)", "version"),
    ("Started basket-service 3.8.0 (build 3.8.0-41, commit 1a2b3c4)", "version"),
    ("Starting inventory-api v5.1.2-rc1 on host inv-01", "version"),
    ("Booted firmware 1.12.3 on till-04", "version"),
    ("Agent upgraded to 7.2.1", "version"),
    # restarts
    ("Service restarted by systemd", "restart"),
    ("Host rebooting for kernel patch", "restart"),
    # configuration reloads and changes
    ("Configuration reloaded from staging-config@4e1c9a2", "config"),
    ("Consumer config loaded: batch.size=500", "config"),
    ("Settings updated by admin console", "config"),
    ("Reloading configuration after SIGHUP", "config"),
    ("job cert-renew-internal is disabled; skipping", "config"),
    # limits and settings
    ("Sync interval changed from 30m to 2m for all shops", "setting"),
    ("HTTP client: maxConnections=4 (default was 64), readTimeout=5000ms", "setting"),
    ("Worker config: max.poll.records=1000 (was 50)", "setting"),
    ("Default currency set to EUR", "setting"),
    ("Request timeout lowered to 2s", "setting"),
    ("Log level changed to DEBUG", "setting"),
    # scaling
    ("Scaled node pool batch-pool from 4 to 12 nodes", "scaling"),
    ("Deployment scaled up after load alert", "deployment"),  # a deployment word wins
    ("api-gateway scaling out to 8 instances", "scaling"),
    ("dns-cache replicas: 2 (no autoscaling configured)", "scaling"),
    # migrations and schema changes
    ("Applied migration 2026_10_20_0848_cleanup", "migration"),
    ("LOG: statement: DROP INDEX IF EXISTS idx_x;", "migration"),
    ("Migrated 4,800 rows to the new orders table", "migration"),
    # keys, certificates and credentials
    ("Signing key rotated: active kid=sig-2026-12 (previous kid=sig-2026-09 retired)", "rotation"),
    ("JWKS cache refreshed (keys: sig-2026-09), next refresh in 24h", "rotation"),
    ("TLS certificate renewed for api.internal.example (NotAfter 2027-03-01)", "rotation"),
    ("Partner OAuth client: refresh token issued 2026-09-02, lifetime 90 days", "rotation"),
    ("Rotated database credentials for reporting-user", "rotation"),
]

# Ordinary lines that must NOT become change markers: each one would take room
# in a size-limited evidence pack.
NOT_CHANGES = [
    "Started Session 4 of User deploy.",  # "deploy" is a user name here
    "(deploy) CMD (/opt/scripts/push-metrics.sh)",
    "Accepted publickey for deploy from 203.0.113.9",
    "Health check OK",
    "Started GET /api/v1/orders/123 for 10.0.0.12",  # an IP address is no version
    "Started Application in 12.345 seconds (process running for 13.1)",
    "Started job export-daily at 02:00",
    "Order 991 status set to SHIPPED",  # business data, not a setting
    "Payment state changed for order 77",
    "Request failed (it was a timeout)",
    "Issued token for user li.chen",  # a per-user token is no credential change
    "Token validated for user li.chen",
    "Cache hit ratio 97% for key prices:S105",
    "Scheduled report daily-sales finished in 4.2s",
    "Waiting for 2 replicas to be ready",
    "Connection pool stats: active=4 idle=16 waiting=0",
    "GET /api/v1/basket 200 18ms",
    "Processed 500 messages from orders.created",
    "User li.chen logged in",
    "Price import finished: 4812 of 4812 rows loaded",
]


@pytest.mark.parametrize(("message", "kind"), CHANGES)
def test_change_lines_are_detected_with_their_kind(message, kind):
    assert change_kind(message) == kind
    assert is_change(message)


@pytest.mark.parametrize("message", NOT_CHANGES)
def test_ordinary_lines_are_not_changes(message):
    assert change_kind(message) is None
    assert not is_change(message)


@pytest.mark.parametrize(("message", "kind"), CHANGES)
def test_the_sql_prefilter_lets_every_change_through(message, kind):
    """The database only returns entries containing a keyword; the patterns then
    decide. A change without any keyword would never reach the patterns."""
    assert any(word in message.lower() for word in CHANGE_KEYWORDS)
