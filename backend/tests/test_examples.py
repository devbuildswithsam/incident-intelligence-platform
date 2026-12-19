"""The examples/ folder (OPS-96): every config file is valid, holds no secret,
and does what its README says. CI also runs the API examples against Docker."""

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from app.core.config import Settings
from app.preprocessing.redaction import Redactor

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
ENV_FILES = sorted(EXAMPLES.rglob("*.env"))
SECRETS = {"GROQ_API_KEY", "GOOGLE_API_KEY", "EMBEDDING_API_KEY", "LANGSMITH_API_KEY"}
# What a user fills in by hand (left empty in the examples, on purpose).
FILLED_IN = {
    "LLM_MODEL": "example-model",
    "GROQ_API_KEY": "example-key",
    "GOOGLE_API_KEY": "example-key",
}


def read_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            name, _, value = line.partition("=")
            values[name.strip()] = value.strip()
    return values


def test_there_are_examples():
    assert {p.name for p in EXAMPLES.iterdir() if p.is_dir()} == {
        "api",
        "llm-providers",
        "mcp-clients",
        "monitoring",
        "redaction",
    }
    for folder in EXAMPLES.iterdir():
        if folder.is_dir():
            assert (folder / "README.md").exists(), folder.name
    assert len(ENV_FILES) == 5


@pytest.mark.parametrize("path", ENV_FILES, ids=lambda p: p.name)
def test_env_snippets_are_valid_settings_without_secrets(path, monkeypatch):
    values = read_env(path)
    fields = {name.upper() for name in Settings.model_fields}
    for name, value in values.items():
        assert name in fields, f"{path.name}: {name} is not a setting"
        if name in SECRETS:
            assert value == "", f"{path.name}: {name} must be empty in an example"
        monkeypatch.setenv(name, value or FILLED_IN.get(name, ""))
    Settings(_env_file=None)  # raises if a value is invalid


def test_custom_redaction_rules_redact_the_sample(monkeypatch):
    rules = read_env(EXAMPLES / "redaction" / "custom-rules.env")["REDACTION_CUSTOM_RULES"]
    monkeypatch.setenv("REDACTION_CUSTOM_RULES", rules)
    redactor = Redactor.from_settings(Settings(_env_file=None))

    text = redactor.redact("EMP-104233 on pay-db-01.corp.example.com, contract CTR-NL-20931").text

    assert text == "<EMPLOYEE_ID_1> on <INTERNAL_HOST_1>, contract <CONTRACT_1>"


def test_mcp_client_configs():
    stdio = json.loads((EXAMPLES / "mcp-clients" / "claude-desktop-stdio.json").read_text("utf-8"))
    server = stdio["mcpServers"]["incident-intelligence"]
    assert server["command"] == "uv"
    assert server["args"][-2:] == ["-m", "app.mcp.server"]

    http = json.loads((EXAMPLES / "mcp-clients" / "mcp-http-token.json").read_text("utf-8"))
    server = http["mcpServers"]["incident-intelligence"]
    assert server["url"] == "http://localhost:8001/mcp"
    # The token comes from the environment; the file holds no secret.
    assert server["headers"]["Authorization"] == "Bearer ${INCIDENT_INTEL_TOKEN}"


def test_prometheus_config_scrapes_the_metrics_with_a_token_file():
    config = yaml.safe_load((EXAMPLES / "monitoring" / "prometheus.yml").read_text("utf-8"))
    (job,) = config["scrape_configs"]
    assert job["metrics_path"] == "/api/metrics"
    assert job["authorization"] == {
        "type": "Bearer",
        "credentials_file": "/etc/prometheus/metrics_token",
    }
    assert job["static_configs"][0]["targets"] == ["host.docker.internal:8000"]


def test_the_sample_log_is_synthetic_and_parses():
    from app.preprocessing.parsers import detect_parser

    lines = (EXAMPLES / "api" / "sample.log").read_text("utf-8").splitlines()
    assert len(lines) == 300
    assert "@" not in "".join(lines)  # no email addresses, even fictional ones
    assert detect_parser(lines).name == "text"


def test_the_python_example_needs_a_token(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location(
        "investigate", EXAMPLES / "api" / "investigate.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv("INCIDENT_INTEL_TOKEN", raising=False)

    assert module.main(["--url", "http://127.0.0.1:9"]) == 2
    assert "INCIDENT_INTEL_TOKEN" in capsys.readouterr().out
