"""The `log_files` table: log files uploaded to an incident.

The file itself lives on disk (settings.upload_dir); this row describes it.
`storage_path` is a name we generate ("7/3f2a....log"), never the name the user
sent, so an upload can't choose where it is written. `original_name` is only
shown to people and used when downloading.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LogFileStatus(StrEnum):
    UPLOADED = "uploaded"  # stored, not parsed yet
    PARSED = "parsed"  # its events are in log_entries
    FAILED = "failed"  # parsing went wrong; the file is kept, see parse_error


class LogFile(Base):
    __tablename__ = "log_files"
    __table_args__ = (
        # The same file (same content) can be uploaded to an incident only once.
        UniqueConstraint("incident_id", "sha256", name="uq_log_files_incident_sha256"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # No separate index: the unique (incident_id, sha256) constraint above
    # already has an index starting with incident_id, which serves
    # "all files of incident 7" too.
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"))
    original_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(255), unique=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # SHA-256 of the content: a fingerprint, to spot duplicates and verify files.
    sha256: Mapped[str] = mapped_column(String(64))
    # Decided by us from the extension, not taken from the browser.
    content_type: Mapped[str] = mapped_column(String(100))
    status: Mapped[LogFileStatus] = mapped_column(
        Enum(
            LogFileStatus,
            name="status",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda members: [member.value for member in members],
            validate_strings=True,
        ),
        default=LogFileStatus.UPLOADED,
    )
    # Set by parsing: which parser read it ("jsonl", "text", "syslog", "raw"),
    # how many entries it produced, or what went wrong.
    format: Mapped[str | None] = mapped_column(String(20))
    entry_count: Mapped[int | None] = mapped_column(Integer)
    parse_error: Mapped[str | None] = mapped_column(Text)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<LogFile {self.id} {self.original_name!r} incident={self.incident_id}>"
