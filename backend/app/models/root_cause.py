"""The `root_causes` table (OPS-30): possible causes of an incident, and their status.

The AI proposes causes; engineers decide. So:

- a cause created by the AI always starts as **suspected**
  (RootCauseService refuses anything else from the AI);
- only the engineer API (PATCH /api/root-causes/{id}/status) changes a status;
- confirming or rejecting needs a note that says why;
- every change is in the audit log: who, when, from -> to, and the note.

    suspected ──► under_investigation ──► confirmed / rejected
    suspected ──► confirmed / rejected        (straight away, with a note)
    under_investigation ──► suspected         (back off)
    confirmed / rejected ──► under_investigation   (reopen)
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RootCauseStatus(StrEnum):
    SUSPECTED = "suspected"
    UNDER_INVESTIGATION = "under_investigation"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class RootCauseSource(StrEnum):
    AI = "ai"
    ENGINEER = "engineer"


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


class RootCause(Base):
    __tablename__ = "root_causes"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    # The investigation that proposed it (None for one an engineer added).
    investigation_id: Mapped[int | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), index=True
    )
    # Its position in that investigation's report (suspected_causes[i]).
    report_index: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    confidence: Mapped[str | None] = mapped_column(String(10))  # low / medium / high (AI)
    source: Mapped[RootCauseSource] = mapped_column(_enum(RootCauseSource, "source"))
    status: Mapped[RootCauseStatus] = mapped_column(_enum(RootCauseStatus, "status"))
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # From the citation check (OPS-29): no cited ID was in the evidence pack.
    unsupported: Mapped[bool] = mapped_column(Boolean, default=False)
    status_note: Mapped[str | None] = mapped_column(Text)
    status_changed_by: Mapped[str | None] = mapped_column(String(100))
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"<RootCause {self.id} incident={self.incident_id} {self.status}>"
