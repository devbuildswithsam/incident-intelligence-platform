"""The `error_groups` table: an incident's errors, grouped by message template.

Derived data: the groups of an incident are recomputed from its log entries
after each upload (delete + insert), so this table never needs manual edits.
See app/preprocessing/grouping.py for the rules.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.evidence.ids import group_evidence_id
from app.models.log_entry import LogLevel


class ErrorGroup(Base):
    __tablename__ = "error_groups"
    __table_args__ = (
        UniqueConstraint("incident_id", "fingerprint", name="uq_error_groups_incident_fingerprint"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    # Stable across recomputes (unlike `id`): used in evidence IDs, EV-GRP-<incident>-<fingerprint>.
    fingerprint: Mapped[str] = mapped_column(String(16))
    rank: Mapped[int] = mapped_column(Integer)  # 1 = most important (spikes, then count)
    template: Mapped[str] = mapped_column(Text)
    service: Mapped[str | None] = mapped_column(String(200))
    level: Mapped[LogLevel | None] = mapped_column(
        Enum(
            LogLevel,
            name="level",
            native_enum=False,
            create_constraint=True,
            length=10,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        )
    )
    count: Mapped[int] = mapped_column(Integer)
    first_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The first few entries of the group: each points back to a file and line.
    sample_entry_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger))
    last_entry_id: Mapped[int | None] = mapped_column(BigInteger)  # the entry at last_seen
    count_before: Mapped[int] = mapped_column(Integer)  # before the incident started
    count_during: Mapped[int] = mapped_column(Integer)  # while the incident was going on
    is_spike: Mapped[bool] = mapped_column(Boolean)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    @property
    def evidence_id(self) -> str:
        return group_evidence_id(self.incident_id, self.fingerprint)

    def __repr__(self) -> str:
        return f"<ErrorGroup {self.id} incident={self.incident_id} rank={self.rank}>"
