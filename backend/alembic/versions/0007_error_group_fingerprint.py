"""error_groups: fingerprint (stable name for evidence IDs) and last_entry_id

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-03

Group ids change every time an incident's groups are recomputed, so evidence
IDs use a fingerprint instead: the first 12 hex characters of
SHA-256(template + U+001F + service + U+001F + level). Existing rows get the
same value computed in SQL as app/preprocessing/grouping.py computes in Python.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BACKFILL = """
UPDATE error_groups SET fingerprint = left(encode(sha256(convert_to(
    template || chr(31) || coalesce(service, '') || chr(31) || coalesce(level, ''),
    'UTF8')), 'hex'), 12)
"""


def upgrade() -> None:
    op.add_column("error_groups", sa.Column("fingerprint", sa.String(length=16), nullable=True))
    op.execute(BACKFILL)
    op.alter_column("error_groups", "fingerprint", nullable=False)
    # The entry at last_seen, as evidence for "the errors stopped". Filled in
    # when the groups are next recomputed (after the next upload).
    op.add_column("error_groups", sa.Column("last_entry_id", sa.BigInteger(), nullable=True))
    op.create_unique_constraint(
        "uq_error_groups_incident_fingerprint", "error_groups", ["incident_id", "fingerprint"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_error_groups_incident_fingerprint", "error_groups", type_="unique")
    op.drop_column("error_groups", "last_entry_id")
    op.drop_column("error_groups", "fingerprint")
