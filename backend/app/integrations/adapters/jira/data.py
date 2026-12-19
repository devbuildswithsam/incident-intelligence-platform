"""Fictional Jira issues for the mock Jira adapter (OPS-76).

Everything here is invented. The issues live in a made-up test project,
OPSDEMO, and describe past bugs of the same fictional systems as Incident Intelligence's
sample incidents and the mock monitoring server, so a related-issue search
finds something useful. They add history (a similar bug last month, a known
setting) and never contradict the sample logs. Some systems have no issues on
purpose.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MockIssue:
    key: str
    summary: str
    type: str
    status: str
    created: str  # ISO date-time, UTC
    description: str
    labels: tuple[str, ...] = ()
    components: tuple[str, ...] = ()
    resolution: str | None = None
    resolved: str | None = None
    comments: tuple[str, ...] = field(default_factory=tuple)


ISSUES: list[MockIssue] = [
    MockIssue(
        "OPSDEMO-101",
        "Payment gateway: acquirer timeouts after connection pool size reset to default",
        "Bug",
        "Done",
        "2026-08-14T09:20:00+00:00",
        "After the 2.2.0 upgrade the acquirer client used its default pool of 10 "
        "connections instead of the configured 50. Under the lunchtime peak, card "
        "authorisations queued and timed out (AcquirerTimeoutException). Restoring "
        "acquirer.pool.max_connections=50 fixed it.",
        ("payments", "config-drift"),
        ("Payment gateway",),
        "Fixed",
        "2026-08-15T11:00:00+00:00",
        (
            "Root cause: the upgrade moved connection settings into library defaults.",
            "Added a startup check that logs the effective pool size.",
        ),
    ),
    MockIssue(
        "OPSDEMO-118",
        "Payment gateway upgrades must re-check acquirer connection settings",
        "Task",
        "To Do",
        "2026-08-16T08:00:00+00:00",
        "Follow-up of OPSDEMO-101: add the acquirer pool and timeout settings to the "
        "release checklist of the payment gateway.",
        ("payments", "release-checklist"),
        ("Payment gateway",),
    ),
    MockIssue(
        "OPSDEMO-124",
        "Mobile checkout API: NullPointerException when no delivery slot is selected",
        "Bug",
        "Done",
        "2026-09-03T13:45:00+00:00",
        "Orders from older app versions have no delivery slot. The slot validator "
        "dereferenced it without a check and returned HTTP 500 at checkout.",
        ("checkout", "mobile"),
        ("Mobile checkout API",),
        "Fixed",
        "2026-09-04T10:30:00+00:00",
        ("Hotfix 3.6.2 treats a missing slot as 'standard delivery'.",),
    ),
    MockIssue(
        "OPSDEMO-131",
        "Inventory database: index rebuild on stock_levels locks the table for minutes",
        "Bug",
        "Done",
        "2026-07-22T07:10:00+00:00",
        "A migration rebuilt the stock_levels indexes without CONCURRENTLY. Stock "
        "lookups from the stores waited on the lock and timed out.",
        ("database", "migration"),
        ("Inventory database",),
        "Fixed",
        "2026-07-22T12:00:00+00:00",
        ("Migrations that rebuild indexes now run in the maintenance window.",),
    ),
    MockIssue(
        "OPSDEMO-137",
        "Loyalty service: points rounding differs between POS and web",
        "Bug",
        "In Progress",
        "2026-10-02T15:00:00+00:00",
        "Points for baskets with discounts are rounded down on the web and to the "
        "nearest point at the tills.",
        ("loyalty",),
        ("Loyalty service",),
    ),
    MockIssue(
        "OPSDEMO-142",
        "Identity provider (SSO): signing certificate expiry not monitored",
        "Bug",
        "Done",
        "2026-06-30T06:40:00+00:00",
        "The SAML signing certificate expired overnight and every sign-in failed with "
        "an invalid signature error until it was rotated.",
        ("sso", "certificates"),
        ("Identity provider (SSO)",),
        "Fixed",
        "2026-06-30T09:15:00+00:00",
        ("An alert now fires 30 days before any certificate expires.",),
    ),
    MockIssue(
        "OPSDEMO-149",
        "Label printing service: wrong decimal separator after locale change",
        "Bug",
        "Done",
        "2026-09-18T10:05:00+00:00",
        "A configuration change set locale.default to a locale with a comma decimal "
        "separator; shelf labels printed 1,99 and the price parser rejected them.",
        ("labels", "config"),
        ("Label printing service",),
        "Fixed",
        "2026-09-18T14:20:00+00:00",
    ),
    MockIssue(
        "OPSDEMO-153",
        "Checkout web service: sessions lost after cache client upgrade",
        "Bug",
        "Done",
        "2026-08-27T16:30:00+00:00",
        "The new session cache client used a different key prefix, so existing "
        "sessions were not found and baskets emptied at login.",
        ("checkout", "cache"),
        ("Checkout web service",),
        "Fixed",
        "2026-08-28T09:00:00+00:00",
    ),
    MockIssue(
        "OPSDEMO-158",
        "Price import job: supplier feed with an extra column stops the import",
        "Bug",
        "Done",
        "2026-10-09T05:50:00+00:00",
        "One supplier added a column to its CSV feed. The parser read prices from the "
        "wrong column and stopped on the first non-numeric value.",
        ("pricing", "import"),
        ("Price import job",),
        "Fixed",
        "2026-10-09T11:10:00+00:00",
    ),
    MockIssue(
        "OPSDEMO-163",
        "Retail POS application: receipt printer driver hangs after paper-out",
        "Bug",
        "Done",
        "2026-05-11T11:00:00+00:00",
        "When a POS receipt printer runs out of paper mid-print, the driver doesn't "
        "recover and the till waits until it is restarted.",
        ("pos", "printers"),
        ("Retail POS application", "POS receipt printers"),
        "Fixed",
        "2026-05-20T10:00:00+00:00",
    ),
    MockIssue(
        "OPSDEMO-170",
        "Order API: edge proxy returns 502 when upstream keep-alive is shorter",
        "Bug",
        "Done",
        "2026-09-25T12:00:00+00:00",
        "The edge proxy reused connections the Order API had already closed. Raising "
        "the upstream keep-alive above the proxy's idle timeout stopped the 502s.",
        ("order-api", "proxy"),
        ("Order API",),
        "Fixed",
        "2026-09-26T08:30:00+00:00",
    ),
]
