"""The common interface every integration adapter implements (ADR 0016).

An adapter answers **reads** only. It names its operations ("search_issues",
"query_metrics", ...) and answers `read(operation, arguments)` with plain
JSON-able data. The caller (`IntegrationService`) records each call, redacts
the answer and makes it citable evidence; the adapter knows nothing about
that. Writes are not part of this interface: they go through an executor that
takes an `ApprovedAction` (Jira: OPS-77).

Adding a connector = one class with `name`, `mode`, `operations`, `check()`
and `read()`, registered in `registry.py`. The investigation engine doesn't
change.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class Operation:
    name: str
    description: str  # shown on System status


@dataclass(frozen=True)
class IncidentFacts:
    """What an adapter may know about an incident to plan its reads. Built by
    Incident Intelligence's code from the incident record, never by the model."""

    incident_id: int
    title: str
    affected_system: str
    started_at: datetime | None  # started, else detected, else created
    incident_ref: str | None = None
    # OPS-81: order / customer references found in the incident's title,
    # description and logs (filled only when the CRM is on).
    order_refs: tuple[str, ...] = ()
    customer_refs: tuple[str, ...] = ()


Read = tuple[str, dict[str, Any]]  # (operation, arguments)


class IntegrationAdapter(Protocol):
    name: str  # "jira", "grafana", "crm"
    mode: str  # "mock" or "real"
    operations: tuple[Operation, ...]

    def check(self) -> str:
        """Can it be reached? Return a short detail ("signed in as …");
        raise IntegrationUnavailable / IntegrationError otherwise."""
        ...

    def read(self, operation: str, arguments: dict[str, Any]) -> Any:
        """Answer a read. Raise IntegrationError if the system says no."""
        ...

    def investigation_reads(self, facts: IncidentFacts) -> list[Read]:
        """The reads an investigation makes for this incident (may be empty).
        The adapter limits them to what's relevant: system, time window,
        configured projects."""
        ...
