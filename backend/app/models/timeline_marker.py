"""The `timeline_markers` table: changes an engineer adds to an incident's timeline.

Many root causes are changes that never show up in the logs: a deployment from
CI, a config change in a console, a firewall rule. Engineers record them here.
Each marker is evidence the AI can cite (EV-MRK-<id>), and adding or deleting
one is recorded in the audit log.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.evidence.ids import marker_evidence_id


class MarkerKind(StrEnum):
    DEPLOYMENT = "deployment"
    CONFIG_CHANGE = "config_change"
    OTHER = "other"


class TimelineMarker(Base):
    __tablename__ = "timeline_markers"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Deleting an incident deletes its markers.
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # when the change happened
    kind: Mapped[MarkerKind] = mapped_column(
        Enum(
            MarkerKind,
            name="kind",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        )
    )
    title: Mapped[str] = mapped_column(String(200))
    details: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def evidence_id(self) -> str:
        return marker_evidence_id(self.id)

    def __repr__(self) -> str:
        return f"<TimelineMarker {self.id} incident={self.incident_id} {self.kind}>"
