"""Pending actions: draft, edit, approve, reject, execute (OPS-31).

This is the **only** code that executes an action, and it can only do so
through `ApprovedAction.from_action`, which refuses anything not approved
(app/integrations/actions.py). Every step is recorded in the audit log.
"""

from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFoundError, RequestRejected, RuleViolation
from app.core.permissions import Permission, current_principal
from app.integrations.actions import ApprovedAction, NotApproved, get_executor
from app.models.investigation import NO_ANALYSIS_MODEL
from app.models.pending_action import ActionStatus, ActionType, PendingAction
from app.repositories.incident_repository import IncidentRepository
from app.repositories.investigation_repository import InvestigationRepository
from app.repositories.pending_action_repository import PendingActionRepository
from app.schemas.pending_action import PAYLOADS
from app.services import action_drafts
from app.services.audit_service import AuditService
from app.services.authorization import authorize
from app.services.mcp_tool_service import McpWriteExecutor
from app.services.root_cause_service import AI_ACTOR

ENTITY = "pending_action"
TARGETS = {
    ActionType.WORK_NOTE: "itsm",
    ActionType.JIRA_DEFECT: "jira",
    ActionType.INCIDENT_UPDATE: "itsm",
    ActionType.MCP_TOOL: "mcp",
}


def _now() -> datetime:
    return datetime.now(UTC)


def check_payload(action_type: ActionType, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload, validated for its type (422 with the problems otherwise)."""
    try:
        model = PAYLOADS[action_type].model_validate(payload)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "payload"
        raise RuleViolation(f"payload.{where}", first["msg"], payload) from error
    checked = model.model_dump(mode="json")
    if action_type == ActionType.MCP_TOOL:
        _check_write_tool(checked)
    return checked


def _check_write_tool(payload: dict[str, Any]) -> None:
    """An MCP tool action must name a configured server and one of its write tools."""
    servers = {server.name: server for server in get_settings().mcp_servers}
    server = servers.get(payload["server"])
    if server is None:
        raise RuleViolation("payload.server", "Not a server in MCP_SERVERS.", payload)
    if payload["tool"] not in server.write_tools:
        message = (
            "A read tool: call it directly, it needs no approval."
            if payload["tool"] in server.read_tools
            else f"Not in {server.name}'s write_tools (MCP_SERVERS)."
        )
        raise RuleViolation("payload.tool", message, payload)


class ActionService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.actions = PendingActionRepository(session)
        self.incidents = IncidentRepository(session)
        self.investigations = InvestigationRepository(session)
        self.audit = audit or AuditService(session)

    # --- reading ----------------------------------------------------------------

    def get(self, action_id: int) -> PendingAction:
        action = self.actions.get(action_id)
        if action is None:
            raise NotFoundError("Action", action_id)
        return action

    def list_for_incident(self, incident_id: int) -> list[PendingAction]:
        self._require_incident(incident_id)
        return self.actions.list_for_incident(incident_id)

    # --- drafting ---------------------------------------------------------------

    def draft_from_investigation(self, investigation_id: int) -> list[PendingAction]:
        """The AI drafts a work note and a Jira defect from the investigation's report."""
        authorize(self.session, Permission.ACTION_CREATE, "draft actions")
        investigation = self.investigations.get(investigation_id)
        if investigation is None:
            raise NotFoundError("Investigation", investigation_id)
        if investigation.report is None:
            raise RequestRejected(409, "This investigation has no report to draft from yet.")
        if investigation.report.model == NO_ANALYSIS_MODEL:  # OPS-62
            raise RequestRejected(
                409, "This report has no AI analysis to draft from: upload evidence first."
            )
        incident = self.incidents.get(investigation.incident_id)
        assert incident is not None  # investigations are deleted with their incident
        report = investigation.report.content
        drafts = [
            (ActionType.WORK_NOTE, action_drafts.work_note(incident, investigation, report)),
            (ActionType.JIRA_DEFECT, action_drafts.jira_defect(incident, investigation, report)),
        ]
        ai_audit = AuditService(self.session, actor=AI_ACTOR)
        created = [
            self._add_draft(incident.id, kind, payload, AI_ACTOR, ai_audit, investigation.id)
            for kind, payload in drafts
        ]
        self.session.commit()
        return created

    def create(self, incident_id: int, action_type: ActionType, payload: dict) -> PendingAction:
        """An engineer drafts an action by hand (it still needs approval)."""
        authorize(self.session, Permission.ACTION_CREATE, "draft an action")
        self._require_incident(incident_id)
        action = self._add_draft(
            incident_id, action_type, payload, self.audit.actor, self.audit, None
        )
        self.session.commit()
        return action

    def _add_draft(
        self,
        incident_id: int,
        action_type: ActionType,
        payload: dict[str, Any],
        created_by: str,
        audit: AuditService,
        investigation_id: int | None,
    ) -> PendingAction:
        action = self.actions.add(
            PendingAction(
                incident_id=incident_id,
                investigation_id=investigation_id,
                type=action_type,
                target_system=TARGETS[action_type],
                payload=check_payload(action_type, payload),
                status=ActionStatus.DRAFT,
                created_by=created_by,
            )
        )
        self.session.flush()
        audit.record(
            action="pending_action.drafted",
            entity_type=ENTITY,
            entity_id=action.id,
            after=self._facts(action) | {"payload": action.payload},
        )
        return action

    # --- engineer decisions ------------------------------------------------------------

    def edit(self, action_id: int, payload: dict[str, Any]) -> PendingAction:
        """Change a draft. Only whoever drafted it, or a lead, may (IIAPP-6)."""
        authorize(self.session, Permission.ACTION_CREATE, "edit an action")
        action = self.get(action_id)
        principal = current_principal()
        if (
            principal is not None
            and action.created_by != principal.name
            and not principal.can(Permission.ACTION_APPROVE)
        ):
            authorize(self.session, Permission.ACTION_APPROVE, "edit someone else's draft")
        self._require(action, {ActionStatus.DRAFT}, "edited")
        before = action.payload
        action.payload = check_payload(action.type, payload)
        self.audit.record(
            action="pending_action.edited",
            entity_type=ENTITY,
            entity_id=action.id,
            before=self._facts(action) | {"payload": before},
            after=self._facts(action) | {"payload": action.payload},
        )
        self.session.commit()
        return action

    def approve(self, action_id: int) -> PendingAction:
        """Approve a draft. Separation of duties (IIAPP-6): whoever drafted it
        can't approve it; with sign-in on, someone else (a lead) must."""
        authorize(self.session, Permission.ACTION_APPROVE, "approve an action")
        action = self.get(action_id)
        self._require(action, {ActionStatus.DRAFT}, "approved")
        principal = current_principal()
        if principal is not None and action.created_by == principal.name:
            self.audit.record(
                action="permission.denied",
                entity_type=ENTITY,
                entity_id=action.id,
                note="separation of duties: the person who drafted an action can't approve it",
            )
            self.session.commit()
            raise RequestRejected(
                403,
                "You drafted this action, so someone else must approve it (separation of duties).",
            )
        action.status = ActionStatus.APPROVED
        action.approved_by = self.audit.actor
        action.approved_at = _now()
        self._record_status(action, ActionStatus.DRAFT, "pending_action.approved")
        self.session.commit()
        return action

    def reject(self, action_id: int, note: str | None) -> PendingAction:
        authorize(self.session, Permission.ACTION_APPROVE, "reject an action")
        action = self.get(action_id)
        old = action.status
        self._require(action, {ActionStatus.DRAFT, ActionStatus.APPROVED}, "rejected")
        action.status = ActionStatus.REJECTED
        action.rejected_by = self.audit.actor
        action.rejected_at = _now()
        action.rejection_note = (note or "").strip() or None
        self._record_status(action, old, "pending_action.rejected", action.rejection_note)
        self.session.commit()
        return action

    # --- executing: the only way to an outside system ------------------------------------

    def execute(self, action_id: int) -> PendingAction:
        authorize(self.session, Permission.ACTION_EXECUTE, "execute an action")
        action = self.actions.get_for_update(action_id)
        if action is None:
            raise NotFoundError("Action", action_id)
        try:
            approved = ApprovedAction.from_action(action)
        except NotApproved as error:
            raise RequestRejected(409, str(error)) from error

        executor = (
            McpWriteExecutor(self.session, self.audit.actor)
            if action.type == ActionType.MCP_TOOL
            else get_executor(action.target_system)
        )
        action.executor = executor.name
        action.executed_by = self.audit.actor
        action.executed_at = _now()
        try:
            action.result = executor.execute(approved)
        except Exception as error:  # the outside system said no: record it, don't crash
            action.status = ActionStatus.FAILED
            action.error = f"{type(error).__name__}: {error}"[:2000]
            self._record_status(
                action, ActionStatus.APPROVED, "pending_action.failed", action.error
            )
        else:
            action.status = ActionStatus.EXECUTED
            self._record_status(action, ActionStatus.APPROVED, "pending_action.executed")
        self.session.commit()
        return action

    # --- helpers --------------------------------------------------------------------

    def _require(self, action: PendingAction, allowed: set[ActionStatus], verb: str) -> None:
        if action.status not in allowed:
            raise RequestRejected(
                409, f"Action {action.id} is {action.status}, so it can't be {verb}."
            )

    def _facts(self, action: PendingAction) -> dict[str, Any]:
        return {
            "incident_id": action.incident_id,
            "type": action.type.value,
            "target_system": action.target_system,
            "status": action.status.value,
        }

    def _record_status(
        self,
        action: PendingAction,
        old: ActionStatus,
        audit_action: str,
        note: str | None = None,
    ) -> None:
        after = self._facts(action)
        if action.result is not None:
            after["result"] = action.result
        self.audit.record(
            action=audit_action,
            entity_type=ENTITY,
            entity_id=action.id,
            before=self._facts(action) | {"status": old.value},
            after=after,
            note=note,
        )

    def _require_incident(self, incident_id: int) -> None:
        if self.incidents.get(incident_id) is None:
            raise NotFoundError("Incident", incident_id)
