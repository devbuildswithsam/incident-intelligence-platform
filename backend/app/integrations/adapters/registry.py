"""Which adapter answers for each system, from the settings (ADR 0016).

Each system has a mode, JIRA_ADAPTER / GRAFANA_ADAPTER / CRM_ADAPTER:

- "off": no adapter; nothing is called (the default).
- "mock": the mock adapter, fictional data, no account.
- "real": the real adapter, if its settings are complete. If not, there is
  no adapter and `missing_settings` lists what to add (System status shows it).

Adapters are listed in `FACTORIES` (filled by the P7 stories). A factory gets
the settings and the HTTP transport, so tests can pass a fake transport.
"""

from collections.abc import Callable

from app.core.config import INTEGRATION_NAMES, Settings
from app.integrations.adapters.base import IntegrationAdapter
from app.integrations.adapters.crm.hubspot import HubSpotAdapter
from app.integrations.adapters.crm.mock import MockCrmAdapter
from app.integrations.adapters.grafana.mock import MockGrafanaAdapter
from app.integrations.adapters.grafana.real import GrafanaAdapter
from app.integrations.adapters.jira.mock import MockJiraAdapter
from app.integrations.adapters.jira.real import JiraCloudAdapter
from app.integrations.http import Transport, urllib_transport

Factory = Callable[[Settings, Transport], IntegrationAdapter]

# name -> mode -> factory. Real and mock adapters are added by their stories.
FACTORIES: dict[str, dict[str, Factory]] = {name: {} for name in INTEGRATION_NAMES}
FACTORIES["jira"] = {"mock": MockJiraAdapter, "real": JiraCloudAdapter}  # OPS-76
FACTORIES["grafana"] = {"mock": MockGrafanaAdapter, "real": GrafanaAdapter}  # OPS-79
FACTORIES["crm"] = {"mock": MockCrmAdapter, "real": HubSpotAdapter}  # OPS-81, OPS-82

# What "real" needs, per system: setting names (as in .env).
REQUIRED: dict[str, tuple[str, ...]] = {
    "jira": ("JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECTS"),
    "grafana": ("GRAFANA_URL", "GRAFANA_TOKEN"),
    "crm": ("HUBSPOT_TOKEN",),
}


def mode(name: str, settings: Settings) -> str:
    return str(getattr(settings, f"{name}_adapter"))


def missing_settings(name: str, settings: Settings) -> list[str]:
    """Settings "real" needs that are empty (only meaningful in real mode)."""
    return [env for env in REQUIRED[name] if not getattr(settings, env.lower())]


def get_adapter(
    name: str, settings: Settings, transport: Transport | None = None
) -> IntegrationAdapter | None:
    """The adapter for `name`, or None when it is off, not configured or not built."""
    current = mode(name, settings)
    if current == "off" or (current == "real" and missing_settings(name, settings)):
        return None
    factory = FACTORIES[name].get(current)
    if factory is None:
        return None
    return factory(settings, transport or urllib_transport)
