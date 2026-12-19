"""The one place Incident Intelligence reads from an integration: Jira, Grafana or the CRM
(P7, ADR 0016).

- `statuses()`: every integration, its mode (off / mock / real) and whether
  it works (System status).
- `call(name, operation, arguments)`: one read through the system's adapter.

Every call, failed and refused ones included, gets a row in the external call
log (`mcp_tool_calls`, `transport` "rest") and an audit event. Arguments and
answers are **redacted** before they are stored, and answers are shortened to
MCP_RESULT_MAX_CHARS, as for MCP tools. A row's ID is its evidence ID,
`EV-TOOL-<id>`, so an investigation can cite it. Answers are untrusted data.
"""

import json
import time
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import INTEGRATION_NAMES, get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.core.permissions import Permission
from app.core.request_context import current_actor
from app.integrations.adapters import registry
from app.integrations.adapters.base import IncidentFacts, IntegrationAdapter, Read
from app.integrations.adapters.crm import common as crm_common
from app.integrations.http import IntegrationError, IntegrationUnavailable, Transport
from app.models.incident import Incident
from app.models.mcp_tool_call import McpCallStatus, McpToolCall
from app.preprocessing.redaction import Redactor
from app.repositories.incident_repository import IncidentRepository
from app.repositories.log_entry_repository import LogEntryRepository
from app.repositories.mcp_tool_call_repository import McpToolCallRepository
from app.services.audit_service import AuditService
from app.services.authorization import authorize
from app.services.mcp_tool_service import UNREACHABLE, shorten

# OPS-81: at most this many matching log messages are scanned for references.
LOG_MESSAGES_SCANNED = 500

STATE_HELP = {
    "off": "Off: nothing is called. Set {env}=mock or real.",
    "not_configured": "Real mode, but settings are missing: {missing}.",
    "not_available": "No {mode} adapter for this system yet.",
}


class IntegrationService:
    def __init__(
        self, session: Session, actor: str | None = None, transport: Transport | None = None
    ) -> None:
        self.session = session
        self.settings = get_settings()
        self.actor = actor or current_actor()
        self.transport = transport
        self.calls = McpToolCallRepository(session)
        self._adapters: dict[str, IntegrationAdapter | None] = {}

    # --- which adapters there are ------------------------------------------------------

    def adapter(self, name: str) -> IntegrationAdapter | None:
        """The adapter for `name`, or None when the system is off or not configured."""
        if name not in INTEGRATION_NAMES:
            raise NotFoundError("Integration", name)
        if name not in self._adapters:
            self._adapters[name] = registry.get_adapter(name, self.settings, self.transport)
        return self._adapters[name]

    def active(self) -> list[IntegrationAdapter]:
        """The integrations that can be asked right now (mock or configured real)."""
        return [a for name in INTEGRATION_NAMES if (a := self.adapter(name)) is not None]

    def statuses(self) -> list[dict[str, Any]]:
        return [self._status(name) for name in INTEGRATION_NAMES]

    def _status(self, name: str) -> dict[str, Any]:
        mode = registry.mode(name, self.settings)
        missing = registry.missing_settings(name, self.settings) if mode == "real" else []
        status: dict[str, Any] = {
            "name": name,
            "mode": mode,
            "state": "off",
            "detail": None,
            "missing": missing,
            "operations": [],
        }
        adapter = self.adapter(name)
        if adapter is None:
            state = "off" if mode == "off" else "not_configured" if missing else "not_available"
            status["state"] = state
            status["detail"] = STATE_HELP[state].format(
                env=f"{name.upper()}_ADAPTER", missing=", ".join(missing), mode=mode
            )
            return status
        status["operations"] = [
            {"name": op.name, "description": op.description} for op in adapter.operations
        ]
        try:
            # The adapter's own words: shortened, and never a credential.
            status["detail"] = adapter.check()[:300]
            status["state"] = "ok"
        except IntegrationError as error:
            status["state"] = "unreachable"
            status["detail"] = str(error)[:300]
        return status

    # --- reads planned from an incident ------------------------------------------------

    def incident_facts(self, incident: Incident) -> IncidentFacts:
        orders: list[str] = []
        customers: list[str] = []
        if self.adapter("crm") is not None:
            orders, customers = self.crm_references(incident)
        return IncidentFacts(
            incident_id=incident.id,
            title=incident.title,
            affected_system=(incident.affected_system or "").strip(),
            started_at=incident.started_at or incident.detected_at or incident.created_at,
            incident_ref=incident.external_ref,
            order_refs=tuple(orders),
            customer_refs=tuple(customers),
        )

    def crm_references(self, incident: Incident) -> tuple[list[str], list[str]]:
        """Order and customer references in the incident's title, description
        and logs (OPS-81). Found by Incident Intelligence's code, never by a model."""
        patterns = [self.settings.crm_order_pattern, self.settings.crm_customer_pattern]
        messages = LogEntryRepository(self.session).messages_matching(
            incident.id, patterns, LOG_MESSAGES_SCANNED
        )
        texts = [incident.title, incident.description or "", *messages]
        return crm_common.find_references(texts, self.settings)

    def planned_reads(self, name: str, facts: IncidentFacts) -> list[Read]:
        """The reads `name`'s adapter plans for this incident (none when off)."""
        adapter = self.adapter(name)
        plan = getattr(adapter, "investigation_reads", None)
        return list(plan(facts)) if adapter is not None and plan is not None else []

    def incident_reads(
        self, name: str, incident_id: int, *, investigation_id: int | None = None
    ) -> list[McpToolCall]:
        """Run the reads `name` plans for an incident (an engineer's "search
        Jira for related issues", or an investigation step). A system that is
        off or not configured is a 409."""
        incident = IncidentRepository(self.session).get(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        if self.adapter(name) is None:
            raise RequestRejected(409, f"{name} can't be called: {self._status(name)['detail']}")
        facts = self.incident_facts(incident)
        return [
            self.call(name, operation, arguments, investigation_id=investigation_id)
            for operation, arguments in self.planned_reads(name, facts)
        ]

    # --- reads -------------------------------------------------------------------------

    def call(
        self,
        name: str,
        operation: str,
        arguments: dict[str, Any] | None = None,
        *,
        investigation_id: int | None = None,
    ) -> McpToolCall:
        """One read. Returns the recorded call (succeeded, failed or refused);
        a system that is off or not configured is a 409. Needs tool:call
        (IIAPP-6), also when an investigation calls it for its requester."""
        authorize(self.session, Permission.TOOL_CALL, f"call {name}/{operation}")
        adapter = self.adapter(name)
        if adapter is None:
            state = self._status(name)
            raise RequestRejected(409, f"{name} can't be called: {state['detail']}")
        arguments = arguments or {}
        redactor = Redactor.from_settings(self.settings)
        record = McpToolCall(
            transport="rest",
            server=name,
            tool=operation,
            access="read",
            arguments=redactor.redact_value(arguments),
            actor=self.actor,
            investigation_id=investigation_id,
            truncated=False,
            duration_ms=0,
        )
        if operation not in {op.name for op in adapter.operations}:
            return self._save(
                record, McpCallStatus.REFUSED, error=f"{name} has no read {operation!r}."
            )
        started = time.monotonic()
        try:
            answer = adapter.read(operation, arguments)
        except IntegrationUnavailable as error:
            return self._save(
                record, McpCallStatus.FAILED, error=f"{UNREACHABLE}{error}", started=started
            )
        except IntegrationError as error:
            message = redactor.redact(str(error)).text[:1000]
            return self._save(record, McpCallStatus.FAILED, error=message, started=started)

        # Redact the whole answer, then shorten it (as for MCP tools, OPS-70).
        limit = self.settings.mcp_result_max_chars
        text = json.dumps(answer, ensure_ascii=False, default=str)
        text = redactor.redact(text[: limit * 4]).text
        record.result, record.truncated = shorten(text, limit)
        return self._save(record, McpCallStatus.SUCCEEDED, started=started)

    def _save(
        self,
        record: McpToolCall,
        status: McpCallStatus,
        *,
        error: str | None = None,
        started: float | None = None,
    ) -> McpToolCall:
        record.status = status
        record.error = error
        if started is not None:
            record.duration_ms = int((time.monotonic() - started) * 1000)
        self.calls.add(record)
        AuditService(self.session, actor=self.actor).record(
            action="integration.called",
            entity_type="mcp_tool_call",
            entity_id=str(record.id),
            after={
                "integration": record.server,
                "operation": record.tool,
                "status": status.value,
                "investigation_id": record.investigation_id,
            },
        )
        self.session.commit()
        return record
