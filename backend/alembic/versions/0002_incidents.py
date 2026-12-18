"""incidents: the incidents table and its INC- number counter

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03

The allowed values (P1-P4, New/In Progress/...) are written out here on
purpose instead of imported from app.models: a migration is a snapshot of
the schema at one point in time and must not change if the Python enums do.
Adding a value later = a new migration that replaces the CHECK constraint.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Counter for human-facing codes: INC-10001, INC-10002, ...
    op.execute(sa.schema.CreateSequence(sa.Sequence("incident_ref_seq", start=10001)))

    op.create_table(
        "incidents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "external_ref",
            sa.String(length=20),
            server_default=sa.text("'INC-' || nextval('incident_ref_seq')"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="New", nullable=False),
        sa.Column("category", sa.String(length=20), server_default="other", nullable=False),
        sa.Column("affected_system", sa.String(length=200), nullable=False),
        sa.Column("environment", sa.String(length=20), server_default="production", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incidents")),
        sa.UniqueConstraint("external_ref", name=op.f("uq_incidents_external_ref")),
        # Allowed values for each fixed choice.
        sa.CheckConstraint(
            "priority IN ('P1', 'P2', 'P3', 'P4')", name=op.f("ck_incidents_priority")
        ),
        sa.CheckConstraint(
            "status IN ('New', 'In Progress', 'On Hold', 'Resolved', 'Closed')",
            name=op.f("ck_incidents_status"),
        ),
        sa.CheckConstraint(
            "category IN ('application', 'infrastructure', 'database', 'network', 'other')",
            name=op.f("ck_incidents_category"),
        ),
        sa.CheckConstraint(
            "environment IN ('production', 'staging', 'test', 'development')",
            name=op.f("ck_incidents_environment"),
        ),
        # Same rules the Pydantic schemas enforce, as a last line of defence.
        sa.CheckConstraint(
            "char_length(btrim(title)) >= 3", name=op.f("ck_incidents_title_min_length")
        ),
        sa.CheckConstraint(
            "detected_at IS NULL OR started_at IS NULL OR detected_at >= started_at",
            name=op.f("ck_incidents_detected_not_before_started"),
        ),
        sa.CheckConstraint(
            "resolved_at IS NULL OR started_at IS NULL OR resolved_at >= started_at",
            name=op.f("ck_incidents_resolved_not_before_started"),
        ),
    )

    # Indexes for the list page's most common filters and default sort.
    op.create_index(op.f("ix_incidents_status"), "incidents", ["status"])
    op.create_index(op.f("ix_incidents_priority"), "incidents", ["priority"])
    op.create_index(op.f("ix_incidents_created_at"), "incidents", ["created_at"])


def downgrade() -> None:
    # Dropping the table also drops its indexes and constraints.
    op.drop_table("incidents")
    op.execute(sa.schema.DropSequence(sa.Sequence("incident_ref_seq")))
