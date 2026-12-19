"""Investigations keep what the guardrails did (IIAPP-8, ADR 0028)

`investigations.guardrails`: the instructions removed from the evidence and
the unredacted values removed from the answer, each with its reason, so the
engineer sees them. NULL: nothing happened (or made before the guardrails).

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-19 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("investigations", sa.Column("guardrails", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("investigations", "guardrails")
