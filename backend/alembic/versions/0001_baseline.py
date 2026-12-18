"""baseline: empty starting point for the schema

Revision ID: 0001
Revises:
Create Date: 2026-12-03

No tables yet. This revision marks "an initialised, empty OpsPilot
database". Every later migration (incidents, audit log, ... from P1) builds
on top of it.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
