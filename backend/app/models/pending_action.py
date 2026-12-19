"""The `pending_actions` table (OPS-31): writes to other systems, waiting for a human.

Incident Intelligence never writes to an outside system (ITSM work notes, Jira defects,
incident updates) on its own. It drafts the change as a pending action; an
engineer edits it, then approves or rejects it. Only an approved action can be
executed, and only through an ActionExecutor (app/integrations/actions.py).

    draft ──► approved ──► executed
      │          │    └──► failed
      └──────────┴──► rejected

Every step is recorded in the audit log.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ActionType(StrEnum):
    WORK_NOTE = "work_note"  # a note on the incident in the ITSM tool
    JIRA_DEFECT = "jira_defect"  # a defect for the development team
    INCIDENT_UPDATE = "incident_update"  # status/priority change in the ITSM tool
    MCP_TOOL = "mcp_tool"  # an external MCP *write* tool, e.g. acknowledge an alert (OPS-72)


class ActionStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"


def _enum(cls: type[StrEnum], name: str) -> Enum:
    return Enum(
        cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class PendingAction(Base):
    __tablename__ = "pending_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    # The investigation whose report it was drafted from (if any).
    investigation_id: Mapped[int | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), index=True
    )
    type: Mapped[ActionType] = mapped_column(_enum(ActionType, "type"))
    target_system: Mapped[str] = mapped_column(String(50))  # "itsm", "jira", "mcp"
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[ActionStatus] = mapped_column(_enum(ActionStatus, "status"))
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    approved_by: Mapped[str | None] = mapped_column(String(100))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[str | None] = mapped_column(String(100))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_note: Mapped[str | None] = mapped_column(Text)
    executed_by: Mapped[str | None] = mapped_column(String(100))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executor: Mapped[str | None] = mapped_column(String(50))  # which executor ran it
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # what the executor returned
    error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"<PendingAction {self.id} {self.type} {self.status}>"
