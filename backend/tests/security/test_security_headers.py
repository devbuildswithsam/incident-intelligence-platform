"""Security: the headers the web server sends (OPS-89).

The browser-facing server is nginx (`frontend/nginx.conf.template`). nginx has
a trap: an `add_header` inside a `location` block *replaces* all the
`add_header`s of the server block. So this test reads the template and checks
that every location ends up with the full set. CI's compose job also asks the
running container (`curl -I`).
"""

import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[3] / "frontend" / "nginx.conf.template"

REQUIRED = {
    "content-security-policy",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "permissions-policy",
}
# What the policy must say: only our own code runs, nobody frames us.
POLICY_RULES = [
    "default-src 'self'",
    "script-src 'self'",
    "object-src 'none'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
]

pytestmark = pytest.mark.skipif(not TEMPLATE.exists(), reason="frontend/ not in this checkout")


def blocks(text: str) -> tuple[str, dict[str, str]]:
    """The server block's own lines, and each location's lines."""
    locations = {
        match.group(1): match.group(2)
        for match in re.finditer(r"location\s+(\S+)\s*\{(.*?)\n\s*\}", text, re.S)
    }
    server = re.sub(r"location\s+\S+\s*\{.*?\n\s*\}", "", text, flags=re.S)
    return server, locations


def headers_in(block: str) -> dict[str, str]:
    return {
        name.lower(): value
        for name, value in re.findall(r'^\s*add_header\s+(\S+)\s+"([^"]*)"\s+always;', block, re.M)
    }


def effective(server: str, location: str) -> dict[str, str]:
    own = headers_in(location)
    return own if re.search(r"^\s*add_header", location, re.M) else headers_in(server)


def test_every_location_sends_every_security_header():
    server, locations = blocks(TEMPLATE.read_text(encoding="utf-8"))
    assert {"/", "/api/", "/assets/"} <= set(locations)
    for path, block in locations.items():
        sent = effective(server, block)
        assert set(sent) >= REQUIRED, (path, REQUIRED - set(sent))
        policy = sent["content-security-policy"]
        for rule in POLICY_RULES:
            assert rule in policy, (path, rule)
        assert "unsafe-inline" not in policy and "unsafe-eval" not in policy, path
        assert sent["x-content-type-options"] == "nosniff"
        assert sent["x-frame-options"] == "DENY"


def test_the_server_version_is_not_advertised():
    assert re.search(r"^\s*server_tokens\s+off;", TEMPLATE.read_text(encoding="utf-8"), re.M)
