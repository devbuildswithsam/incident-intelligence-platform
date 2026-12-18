"""Waiting jobs and steps, and jobs.question (OPS-64)

- jobs.status and job_steps.status get a new value, "waiting": a step asked
  a person something and the job stopped until the answer (or the timeout).
  Both are VARCHAR + CHECK, so the CHECK rules are replaced by hand.
- jobs.question: the open question (text, options, default, deadline).

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-05 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.elements import conv

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_STATUSES = ("queued", "running", "succeeded", "failed")
STEP_STATUSES = ("pending", "running", "succeeded", "failed", "skipped")
# conv(): the names are final, not run through the naming convention again.
JOB_CHECK = conv("ck_jobs_status")
STEP_CHECK = conv("ck_job_steps_step_status")


def _check(statuses: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{status}'" for status in statuses) + ")"


def _replace(table: str, name: str, statuses: tuple[str, ...]) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, _check(statuses))


def upgrade() -> None:
    _replace("jobs", JOB_CHECK, (*JOB_STATUSES, "waiting"))
    _replace("job_steps", STEP_CHECK, (*STEP_STATUSES, "waiting"))
    op.add_column(
        "jobs", sa.Column("question", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )


def downgrade() -> None:
    # A waiting job can't be expressed without the new value: it failed.
    op.execute(
        "UPDATE jobs SET status = 'failed', error = 'Waiting for an answer when the "
        "database was downgraded.' WHERE status = 'waiting'"
    )
    op.execute("UPDATE job_steps SET status = 'failed' WHERE status = 'waiting'")
    op.drop_column("jobs", "question")
    _replace("job_steps", STEP_CHECK, STEP_STATUSES)
    _replace("jobs", JOB_CHECK, JOB_STATUSES)
