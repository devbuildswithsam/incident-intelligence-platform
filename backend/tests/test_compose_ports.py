"""Docker Compose publishes every port on 127.0.0.1 only, on a port set in .env (OPS-94)."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

# service -> (setting for the port on your machine, its default, the port inside)
EXPECTED = {
    "db": ("POSTGRES_PORT", "5432", "5432"),
    "backend": ("OPSPILOT_API_PORT", "8000", "8000"),
    "mcp": ("OPSPILOT_MCP_PORT", "8001", "8001"),
    "mcp-monitoring": ("OPSPILOT_MONITORING_PORT", "8002", "8002"),
    "grafana": ("GRAFANA_PORT", "3000", "3000"),
    "frontend": ("OPSPILOT_WEB_PORT", "8080", "80"),
    "qdrant": ("QDRANT_PORT", "6333", "6333"),
}
PORT = re.compile(r"^127\.0\.0\.1:\$\{(?P<name>[A-Z_]+):-(?P<default>\d+)\}:(?P<inside>\d+)$")


def test_every_published_port_is_local_and_configurable():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    published = {name: s["ports"] for name, s in compose["services"].items() if "ports" in s}

    assert published.keys() == EXPECTED.keys()
    for service, ports in published.items():
        assert len(ports) == 1, service
        match = PORT.match(ports[0])
        assert match, f"{service}: {ports[0]} must look like 127.0.0.1:${{NAME:-default}}:port"
        assert (match["name"], match["default"], match["inside"]) == EXPECTED[service]


def test_the_port_settings_are_in_env_example():
    names = {
        line.split("=", 1)[0]
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    }
    for setting, _, _ in EXPECTED.values():
        assert setting in names, setting
