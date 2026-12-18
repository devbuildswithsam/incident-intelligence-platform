"""API shapes for external MCP servers and tool calls (OPS-70)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class McpToolStatus(BaseModel):
    name: str
    description: str  # the server's own words: untrusted, for engineers only
    read_only_hint: bool | None
    access: Literal["read", "write", "not_allowed"]
    warning: str | None
    offered: bool  # False: listed in MCP_SERVERS, but the server doesn't have it


class McpServerStatus(BaseModel):
    name: str
    transport: Literal["http", "stdio"]
    target: str
    reachable: bool
    error: str | None
    tools: list[McpToolStatus]


class McpToolCallCreate(BaseModel):
    server: str = Field(min_length=1, max_length=100)
    tool: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)


class McpToolCallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_id: str
    created_at: datetime
    transport: str  # "mcp" or "rest" (an integration adapter, P7)
    server: str
    tool: str
    access: str
    arguments: dict[str, Any]
    status: Literal["succeeded", "failed", "refused"]
    error: str | None
    result: str | None  # redacted, shortened
    truncated: bool
    duration_ms: int
    actor: str
    investigation_id: int | None
    action_id: int | None


# --- integrations (P7, ADR 0016) ------------------------------------------------------


class IntegrationOperation(BaseModel):
    name: str
    description: str


class IntegrationStatus(BaseModel):
    name: str  # jira, grafana, crm
    mode: Literal["off", "mock", "real"]
    state: Literal["off", "not_configured", "not_available", "ok", "unreachable"]
    detail: str | None
    missing: list[str]  # setting names "real" still needs (never their values)
    operations: list[IntegrationOperation]


class IntegrationCallCreate(BaseModel):
    operation: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


# --- alert triggers (OPS-80) ------------------------------------------------------------


class TriggerOutcomeRead(BaseModel):
    key: str  # the alert's fingerprint
    state: Literal["firing", "resolved"]
    outcome: Literal["created", "updated", "unchanged", "ignored"]
    incident_id: int | None
    external_ref: str | None


class AlertWebhookResult(BaseModel):
    received: int  # alerts in the notification that were firing or resolved
    outcomes: list[TriggerOutcomeRead]
