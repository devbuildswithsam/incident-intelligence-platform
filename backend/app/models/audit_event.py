"""The `audit_events` table: an append-only history of every important change.

One row = one thing that happened: "local-engineer changed incident 7's
status from New to Resolved at 10:42". Rows are only ever added. A database
trigger (in the baseline migration) rejects UPDATE, DELETE and TRUNCATE, so history can't
be rewritten, not even with raw SQL.

Never put secrets or raw log content in `before` / `after`: the audit log is
kept forever and shown in the UI.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        # "Show the history of incident 7, oldest first": the main query.
        Index("ix_audit_events_entity", "entity_type", "entity_id", "occurred_at"),
    )

    # BIGINT: an audit log only grows, so it gets a bigger number range.
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Who did it. A fixed local user until login exists (AUDIT_DEFAULT_ACTOR).
    actor: Mapped[str] = mapped_column(String(100))
    # What happened, as "<entity>.<verb>": incident.created, incident.updated ...
    action: Mapped[str] = mapped_column(String(100))
    # Which record it happened to. entity_id is text so any kind of ID fits.
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(64))
    # Values before and after the change (JSONB: JSON stored in binary form,
    # searchable by Postgres). Created records have only `after`.
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Optional free-text reason ("customer confirmed fix").
    note: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"<AuditEvent {self.action} {self.entity_type}:{self.entity_id} by {self.actor}>"
