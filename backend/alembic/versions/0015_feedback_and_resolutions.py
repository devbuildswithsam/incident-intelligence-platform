"""report_feedback and validated_resolutions (OPS-33)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-04 00:20:41.576267
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "report_feedback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("report_id", sa.Integer(), nullable=True),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column(
            "rating",
            sa.Enum(
                "useful",
                "partly",
                "not_useful",
                name="rating",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("schema_version", sa.String(length=20), nullable=False),
        sa.Column("prompt_version", sa.String(length=50), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name=op.f("fk_report_feedback_incident_id_incidents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["rca_reports.id"],
            name=op.f("fk_report_feedback_report_id_rca_reports"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_feedback")),
    )
    op.create_index(
        op.f("ix_report_feedback_incident_id"), "report_feedback", ["incident_id"], unique=False
    )
    op.create_index(
        op.f("ix_report_feedback_prompt_version"),
        "report_feedback",
        ["prompt_version"],
        unique=False,
    )
    op.create_index(
        op.f("ix_report_feedback_report_id"), "report_feedback", ["report_id"], unique=False
    )
    op.create_table(
        "validated_resolutions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("root_cause_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.String(length=100), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name=op.f("fk_validated_resolutions_incident_id_incidents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["root_cause_id"],
            ["root_causes.id"],
            name=op.f("fk_validated_resolutions_root_cause_id_root_causes"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_validated_resolutions")),
        sa.UniqueConstraint("incident_id", name=op.f("uq_validated_resolutions_incident_id")),
    )


def downgrade() -> None:
    op.drop_table("validated_resolutions")
    op.drop_index(op.f("ix_report_feedback_report_id"), table_name="report_feedback")
    op.drop_index(op.f("ix_report_feedback_prompt_version"), table_name="report_feedback")
    op.drop_index(op.f("ix_report_feedback_incident_id"), table_name="report_feedback")
    op.drop_table("report_feedback")
