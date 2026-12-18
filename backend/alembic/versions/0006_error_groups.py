"""error_groups: an incident's errors grouped by message template

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03

Derived data, recomputed from log_entries after each upload.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "error_groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("template", sa.Text(), nullable=False),
        sa.Column("service", sa.String(length=200), nullable=True),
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
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sample_entry_ids", postgresql.ARRAY(sa.BigInteger()), nullable=False),
        sa.Column("count_before", sa.Integer(), nullable=False),
        sa.Column("count_during", sa.Integer(), nullable=False),
        sa.Column("is_spike", sa.Boolean(), nullable=False),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name=op.f("fk_error_groups_incident_id_incidents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_error_groups")),
    )
    op.create_index(
        op.f("ix_error_groups_incident_id"), "error_groups", ["incident_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_error_groups_incident_id"), table_name="error_groups")
    op.drop_table("error_groups")
