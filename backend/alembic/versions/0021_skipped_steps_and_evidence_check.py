"""Skipped job steps and investigations.evidence_check (OPS-62)

- job_steps.status gets a new value, "skipped": the job type decided before
  running a step that it isn't needed this time (its message says why).
  Status is VARCHAR + CHECK, so the CHECK rule is replaced; Alembic's
  autogenerate doesn't notice CHECK changes, hence by hand.
- investigations.evidence_check: what the investigation had to work with and
  the gaps found (app/preprocessing/evidence_check.py).

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-05 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.elements import conv

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = ("pending", "running", "succeeded", "failed")
NEW_STATUSES = (*OLD_STATUSES, "skipped")
# conv(): the name is final, not run through the naming convention again.
STATUS_CHECK = conv("ck_job_steps_step_status")


def _status_check(statuses: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{status}'" for status in statuses) + ")"


def upgrade() -> None:
    op.drop_constraint(STATUS_CHECK, "job_steps", type_="check")
    op.create_check_constraint(STATUS_CHECK, "job_steps", _status_check(NEW_STATUSES))
    op.add_column(
        "investigations",
        sa.Column("evidence_check", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("investigations", "evidence_check")
    # A skipped step counts as done for the old code.
    op.execute("UPDATE job_steps SET status = 'succeeded' WHERE status = 'skipped'")
    op.drop_constraint(STATUS_CHECK, "job_steps", type_="check")
    op.create_check_constraint(STATUS_CHECK, "job_steps", _status_check(OLD_STATUSES))
