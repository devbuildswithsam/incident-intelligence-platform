"""Change detection: does a log message announce that something was changed?

Used for the timeline's change markers (OPS-22) and so for the evidence pack
the model sees. Checked on every entry, whatever its level: most changes are
logged at INFO ("Started payment-gateway 2.4.0", "Configuration reloaded"),
while the error groups only hold WARN and above. A change the pack leaves out
is a change the model can't reason from (OPS-55).

The rules are generic patterns, one family per kind of change. Each one is
written to stay quiet on ordinary INFO lines ("Health check OK", "Started
Session 4 of User deploy", "Order status set to SHIPPED"): every change marker
takes room in a size-limited pack, so noise has a price. The tests list
examples of both.

Pure Python: no database, no FastAPI.
"""

import re

_I = re.IGNORECASE

# A version number like 2.4.0 or v3.8.0-rc1, but not an IP address (10.0.0.12)
# or a duration (12.345 seconds): exactly three dot-separated parts.
_VERSION = r"(?<![\w.])v?\d+\.\d+\.\d+(?:[-+][\w.]+)?(?![\w.]*\.\d)"

# (kind, pattern). The first family that matches names the kind.
CHANGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "deployment",
        re.compile(
            # Not plain "deploy": on servers that's often a user name ("User deploy").
            r"\b(?:deploy(?:ed|ments?|ing)|rollout|rolled (?:out|back)|roll(?:ing)? back"
            r"|rollback|released?|failover|feature flag)\b",
            _I,
        ),
    ),
    (
        "version",
        re.compile(
            # "Started payment-gateway 2.4.0", "Starting api v3.8.0-rc1", "upgraded to 2.1.0",
            # "(previous version 2.3.7)".
            rf"\b(?:start(?:ed|ing)|launch(?:ed|ing)|boot(?:ed|ing))\b[^\n]{{0,80}}?{_VERSION}"
            r"|\bupgrade[ds]?\b|\bdowngrade[ds]?\b"
            r"|\b(?:new|previous|old|running) version\b",
            _I,
        ),
    ),
    (
        "restart",
        re.compile(r"\b(?:restart(?:ed|ing)?|reboot(?:ed|ing)?)\b", _I),
    ),
    (
        "config",
        re.compile(
            r"\b(?:config(?:uration)?|settings?|properties)\s+"
            r"(?:change[ds]?|reload(?:ed|ing)?|update[ds]?|loaded|applied)\b"
            r"|\breload(?:ed|ing)\s+(?:the\s+)?(?:config(?:uration)?|settings)\b"
            r"|\b(?:disabled|enabled)\b",
            _I,
        ),
    ),
    (
        "setting",
        re.compile(
            # "Sync interval changed from 15m to 5m", "maxConnections=5 (default was 50)",
            # "max.poll.records=2000 (was 100)", "Default locale set to en_US".
            r"\bchanged\s+from\s+\S+\s+to\b"
            r"|\b(?:was|previously)\s+v?\d[\w.%]*\s*\)"
            r"|\b(?:default|limit|timeout|interval|level|size|max\w*|min\w*|pool|threshold"
            r"|locale|replicas?|retries|rate|capacity|quota)\b[^\n.;]{0,40}?"
            r"\b(?:set|changed|lowered|raised|increased|decreased|reduced)\s+to\b",
            _I,
        ),
    ),
    (
        "scaling",
        re.compile(
            # "Scaled node pool web from 6 to 18 nodes", "scaled up", "replicas: 2".
            r"\bscal(?:ed|ing)\s+(?:up|down|out|in)\b"
            r"|\bscal(?:ed|ing)\b[^\n]{0,80}?\b(?:from|to)\s+\d+"
            r"|\breplicas?\s*(?:[:=]|set to|changed to)\s*\d+",
            _I,
        ),
    ),
    (
        "migration",
        re.compile(
            r"\bmigrat(?:ion|ions|ed)\b|\bschema change\b"
            r"|\b(?:ALTER|DROP|CREATE)\s+(?:TABLE|INDEX)\b",
            _I,
        ),
    ),
    (
        "rotation",
        re.compile(
            # Keys, certificates and other credentials replaced or (re)loaded:
            # "Signing key rotated", "JWKS cache refreshed", "certificate renewed",
            # "refresh token issued 2026-09-02". Plain per-user tokens ("Issued
            # token for user ...") are not changes.
            r"\b(?:(?:signing|api|encryption|private|public|access|master)\s+keys?|jwks"
            r"|key\s?(?:set|store|pair)|keystore|truststore|certificates?|certs?|secrets?"
            r"|credentials?|refresh\s+tokens?|client\s+secret)\b[^\n]{0,40}?"
            r"\b(?:rotat(?:ed|ing|ion)|renew(?:ed|al)|issued|replaced|revoked|regenerated"
            r"|refreshed|reloaded|re-?imported)\b"
            r"|\b(?:rotat(?:ed|ing)|renew(?:ed|ing))\b[^\n]{0,40}?"
            r"\b(?:keys?|certificates?|certs?|secrets?|credentials?)\b",
            _I,
        ),
    ),
)

# The SQL pre-filter: cheap "contains" checks before the patterns above. Every
# message a pattern matches contains at least one of these (a test checks it).
CHANGE_KEYWORDS = (
    # deployment, version, restart
    "deploy", "rollout", "rolled", "rollback", "roll back", "release", "failover",
    "feature flag", "start", "launch", "boot", "upgrade", "downgrade", "version",
    "restart", "reboot",
    # config and settings
    "config", "setting", "properties", "reload", "disabled", "enabled",
    "changed", "was ", "previously", "set to", "changed to", "lowered to", "raised to",
    "increased to", "decreased to", "reduced to",
    # scaling, migration
    "scal", "replica", "migrat", "schema", "alter ", "drop ", "create ",
    # keys and certificates
    "key", "jwks", "cert", "secret", "credential", "token", "rotat", "renew",
)  # fmt: skip


def change_kind(message: str) -> str | None:
    """The kind of change the message announces, or None if it isn't one."""
    for kind, pattern in CHANGE_PATTERNS:
        if pattern.search(message):
            return kind
    return None


def is_change(message: str) -> bool:
    return change_kind(message) is not None
