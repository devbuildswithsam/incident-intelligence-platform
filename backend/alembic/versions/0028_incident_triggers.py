"""incidents.trigger_*: incidents opened by an alert (OPS-80)

A Grafana alert (webhook or polling) can open an incident. These columns
remember which alert did it, so repeated notifications update that incident
instead of creating duplicates. A partial unique index allows only one *open*
(not Resolved or Closed) incident per alert.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-06 01:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0028"
down_revision: str | Sequence[str] | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("incidents", sa.Column("trigger_source", sa.String(length=20), nullable=True))
    op.add_column("incidents", sa.Column("trigger_key", sa.String(length=200), nullable=True))
    op.add_column("incidents", sa.Column("trigger_state", sa.String(length=20), nullable=True))
    op.add_column(
        "incidents", sa.Column("trigger_seen_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "uq_incidents_open_trigger",
        "incidents",
        ["trigger_source", "trigger_key"],
        unique=True,
        postgresql_where=sa.text(
            "trigger_key IS NOT NULL AND status NOT IN ('Resolved', 'Closed')"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_incidents_open_trigger", table_name="incidents")
    for column in ("trigger_seen_at", "trigger_state", "trigger_key", "trigger_source"):
        op.drop_column("incidents", column)
