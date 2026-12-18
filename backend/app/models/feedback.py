"""Engineer feedback on RCA reports, and validated resolutions (OPS-33).

- `report_feedback`: how useful a report was (useful / partly / not useful)
  with an optional comment. It copies the report's schema version, prompt
  version and model, so ratings can be compared per prompt version even if
  reports are deleted later.
- `validated_resolutions`: what actually fixed the incident, written by an
  engineer, optionally linked to the confirmed root cause. One per incident.
  P4 indexes these for "similar incidents" search.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Rating(StrEnum):
    USEFUL = "useful"
    PARTLY = "partly"
    NOT_USEFUL = "not_useful"


class ReportFeedback(Base):
    __tablename__ = "report_feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int | None] = mapped_column(
        ForeignKey("rca_reports.id", ondelete="SET NULL"), index=True
    )
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    rating: Mapped[Rating] = mapped_column(
        Enum(
            Rating,
            name="rating",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        )
    )
    comment: Mapped[str | None] = mapped_column(Text)
    # Copied from the report: what was rated.
    schema_version: Mapped[str] = mapped_column(String(20))
    prompt_version: Mapped[str] = mapped_column(String(50), index=True)
    model: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ValidatedResolution(Base):
    __tablename__ = "validated_resolutions"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), unique=True
    )
    text: Mapped[str] = mapped_column(Text)
    # The confirmed root cause it fixed (optional).
    root_cause_id: Mapped[int | None] = mapped_column(
        ForeignKey("root_causes.id", ondelete="SET NULL")
    )
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[str] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
