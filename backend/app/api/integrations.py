"""Integrations (P7, ADR 0016): Jira, Grafana and the CRM.

Only reads here, plus Grafana's alert webhook (OPS-80), which opens
incidents. Writes to other systems (a Jira defect) run only for an approved
pending action.
"""

import hmac
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.api.security import public, requires
from app.core.config import get_settings
from app.core.permissions import Permission
from app.db.session import get_db
from app.integrations.adapters.grafana.alerts import AlertParser
from app.models.mcp_tool_call import McpCallStatus
from app.schemas.mcp import (
    AlertWebhookResult,
    IntegrationCallCreate,
    IntegrationStatus,
    McpToolCallRead,
    TriggerOutcomeRead,
)
from app.services.alert_trigger_service import AlertTriggerService
from app.services.integration_service import IntegrationService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["integrations"])


def get_integration_service(db: Annotated[Session, Depends(get_db)]) -> IntegrationService:
    return IntegrationService(db)


Service = Annotated[IntegrationService, Depends(get_integration_service)]


@router.get("/integrations")
@requires(Permission.INCIDENT_READ)
def list_integrations(service: Service) -> list[IntegrationStatus]:
    """Each integration: its mode (off / mock / real), whether it works, and the
    settings real mode still needs (names only, never values)."""
    return [IntegrationStatus.model_validate(item) for item in service.statuses()]


@router.post(
    "/integrations/{name}/calls",
    responses={
        403: {"description": "The integration has no such read; the refusal is recorded"},
        404: {"description": "No such integration"},
        409: {"description": "The integration is off or not configured"},
    },
)
@requires(Permission.TOOL_CALL)
def call_integration(
    name: Annotated[str, Path(max_length=20)], data: IntegrationCallCreate, service: Service
) -> McpToolCallRead:
    """One read, as an engineer's check. Recorded, redacted and audited like an
    MCP tool call; a failed read comes back with status "failed"."""
    call = service.call(name, data.operation, data.arguments)
    if call.status == McpCallStatus.REFUSED:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Refused (call {call.id}): {call.error}")
    return McpToolCallRead.model_validate(call)


@router.post(
    "/incidents/{incident_id}/integrations/{name}",
    responses={
        404: {"description": "No such incident or integration"},
        409: {"description": "The integration is off or not configured"},
    },
)
@requires(Permission.TOOL_CALL)
def incident_reads(
    incident_id: Annotated[int, Path(ge=1, le=2_147_483_647)],
    name: Annotated[str, Path(max_length=20)],
    service: Service,
) -> list[McpToolCallRead]:
    """Run the reads the integration plans for this incident, e.g. "related Jira
    issues": the same reads an investigation makes. Each is recorded and citable."""
    return [
        McpToolCallRead.model_validate(call) for call in service.incident_reads(name, incident_id)
    ]


# --- Grafana's alert webhook (OPS-80) -------------------------------------------------


def check_grafana_secret(authorization: Annotated[str | None, Header()] = None) -> None:
    """The webhook is off without GRAFANA_WEBHOOK_SECRET, and refuses a request
    that doesn't send it as "Authorization: Bearer <secret>"."""
    secret = get_settings().grafana_webhook_secret
    if secret is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "The Grafana webhook is off: set GRAFANA_WEBHOOK_SECRET."
        )
    scheme, _, sent = (authorization or "").partition(" ")
    expected = secret.get_secret_value().encode()
    # compare_digest takes as long for a near miss as for a wild guess.
    if scheme.lower() != "bearer" or not hmac.compare_digest(sent.strip().encode(), expected):
        logger.warning("Grafana webhook: refused a request with a missing or wrong secret")
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Wrong or missing webhook secret.",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.post(
    "/integrations/grafana/webhook",
    dependencies=[Depends(check_grafana_secret)],
    responses={
        401: {"description": "Wrong or missing secret"},
        404: {"description": "The webhook is off (GRAFANA_WEBHOOK_SECRET isn't set)"},
    },
)
@public  # Grafana can't sign in; check_grafana_secret guards it instead
def grafana_webhook(
    payload: Annotated[dict[str, Any], Body()], db: Annotated[Session, Depends(get_db)]
) -> AlertWebhookResult:
    """Grafana's webhook contact point posts alert notifications here. A firing
    alert opens an incident (or updates the one it opened: no duplicates); a
    resolved alert is noted on its incident, whose status stays the engineers'
    call. Every created or changed incident is audited (actor "grafana")."""
    notices = AlertParser(get_settings()).from_webhook(payload)
    outcomes = AlertTriggerService(db, actor="grafana").receive(notices)
    return AlertWebhookResult(
        received=len(notices),
        outcomes=[TriggerOutcomeRead.model_validate(o, from_attributes=True) for o in outcomes],
    )
