"""log_entries: parsed log events; parsing results on log_files

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03

- New table log_entries: one row per log event, pointing back to its file
  and line numbers.
- log_files gets format, entry_count and parse_error, and two new statuses
  (parsed, failed). Status is VARCHAR + CHECK, so the CHECK rule is replaced;
  Alembic's autogenerate doesn't notice CHECK changes, hence by hand.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.elements import conv

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = ("uploaded",)
NEW_STATUSES = ("uploaded", "parsed", "failed")
# conv(): the name is final, not run through the naming convention again.
STATUS_CHECK = conv("ck_log_files_status")


def _status_check(statuses: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{status}'" for status in statuses) + ")"


def upgrade() -> None:
    op.create_table(
        "log_entries",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("log_file_id", sa.Integer(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("end_line_no", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "level",
            sa.Enum(
                "DEBUG",
                "INFO",
                "WARN",
                "ERROR",
                "FATAL",
                name="level",
                native_enum=False,
                create_constraint=True,
                length=10,
            ),
            nullable=True,
        ),
        sa.Column("service", sa.String(length=200), nullable=True),
        sa.Column("host", sa.String(length=200), nullable=True),
        sa.Column("logger", sa.String(length=300), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("trace_id", sa.String(length=100), nullable=True),
        sa.Column("request_id", sa.String(length=100), nullable=True),
        sa.Column("transaction_id", sa.String(length=100), nullable=True),
        sa.Column("stack_trace", sa.Text(), nullable=True),
        sa.Column("attributes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("raw", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["log_file_id"],
            ["log_files.id"],
            name=op.f("fk_log_entries_log_file_id_log_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_log_entries")),
        sa.UniqueConstraint("log_file_id", "line_no", name="uq_log_entries_file_line"),
    )

    op.add_column("log_files", sa.Column("format", sa.String(length=20), nullable=True))
    op.add_column("log_files", sa.Column("entry_count", sa.Integer(), nullable=True))
    op.add_column("log_files", sa.Column("parse_error", sa.Text(), nullable=True))
    op.drop_constraint(STATUS_CHECK, "log_files", type_="check")
    op.create_check_constraint(STATUS_CHECK, "log_files", _status_check(NEW_STATUSES))


def downgrade() -> None:
    # Files parsed (or failed) under 0005 go back to plain "uploaded".
    op.execute("UPDATE log_files SET status = 'uploaded' WHERE status <> 'uploaded'")
    op.drop_constraint(STATUS_CHECK, "log_files", type_="check")
    op.create_check_constraint(STATUS_CHECK, "log_files", _status_check(OLD_STATUSES))
    op.drop_column("log_files", "parse_error")
    op.drop_column("log_files", "entry_count")
    op.drop_column("log_files", "format")
    op.drop_table("log_entries")
