"""Pydantic schema for audit events returned by the API (used from OPS-12).

Read-only: there is no create/update schema, because audit events are only
ever written by the AuditService, never sent by clients.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    occurred_at: datetime
    actor: str
    action: str
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    note: str | None
