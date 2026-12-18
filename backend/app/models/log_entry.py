"""The `log_entries` table: one row per log event, in a normalised shape.

Whatever format a file had (JSON lines, text, syslog), its events end up here
with the same columns, so later features (search, timelines, RCA evidence)
work on all of them. `log_file_id` + `line_no` (and `end_line_no` for stack
traces) point back to exactly where in which file an event came from.

`raw` is the original text. It may contain personal data or secrets, so it
stays in our database: it is never sent to an LLM or embedding provider
(redaction comes first, in a later story).
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.evidence.ids import log_evidence_id


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARN = "WARN"
    ERROR = "ERROR"
    FATAL = "FATAL"


class LogEntry(Base):
    __tablename__ = "log_entries"
    __table_args__ = (
        # One entry starts at a given line of a file. Its index (starting with
        # log_file_id) also serves "all entries of file 7, in order".
        UniqueConstraint("log_file_id", "line_no", name="uq_log_entries_file_line"),
    )

    # BigInteger: a few large files already mean millions of rows.
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Deleting a log file deletes its entries.
    log_file_id: Mapped[int] = mapped_column(ForeignKey("log_files.id", ondelete="CASCADE"))
    line_no: Mapped[int] = mapped_column(Integer)  # first line, 1-based
    end_line_no: Mapped[int] = mapped_column(Integer)  # last line (stack traces)
    timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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
    service: Mapped[str | None] = mapped_column(String(200))
    host: Mapped[str | None] = mapped_column(String(200))
    logger: Mapped[str | None] = mapped_column(String(300))
    message: Mapped[str] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(String(100))
    request_id: Mapped[str | None] = mapped_column(String(100))
    transaction_id: Mapped[str | None] = mapped_column(String(100))
    stack_trace: Mapped[str | None] = mapped_column(Text)
    # Everything else the line had (thread, pid, client_ip, duration_ms, ...).
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    raw: Mapped[str] = mapped_column(Text)  # local only, never sent to an LLM

    @property
    def evidence_id(self) -> str:
        """EV-LOG-<file>:<line>: how reports and the UI point at this entry."""
        return log_evidence_id(self.log_file_id, self.line_no)

    def __repr__(self) -> str:
        return f"<LogEntry {self.id} file={self.log_file_id} line={self.line_no}>"
