"""RBAC and JWT sign-in (IIAPP-6, ADR 0026)

- `users.role` may be `lead` (approves actions, confirms root causes).
  Existing users keep their roles.
- `refresh_tokens` replaces `user_sessions`: refresh tokens rotate on use and
  are revocable by family. Existing sessions end (everyone signs in again).
- `api_tokens.scopes`: the permissions a token may use. Existing tokens get
  every permission, so they keep doing what their owner's role allows.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-19 15:00:00.000000
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0033"
down_revision: str | Sequence[str] | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALL_PERMISSIONS = [
    "account:self", "incident:read", "incident:write", "investigation:run",
    "investigation:manage", "rootcause:confirm", "action:create", "action:approve",
    "action:execute", "knowledge:read", "knowledge:write", "knowledge:manage",
    "tool:call", "eval:run", "user:manage",
]  # fmt: skip


def _roles(*names: str) -> str:
    return "role IN (" + ", ".join(f"'{name}'" for name in names) + ")"


def upgrade() -> None:
    op.drop_constraint("user_role", "users", type_="check")
    op.create_check_constraint("user_role", "users", _roles("viewer", "engineer", "lead", "admin"))

    op.drop_index("ix_user_sessions_user_id", table_name="user_sessions")
    op.drop_table("user_sessions")
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("family_id", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])

    op.add_column(
        "api_tokens",
        sa.Column(
            "scopes",
            JSONB(),
            nullable=False,
            server_default=sa.text(f"'{json.dumps(ALL_PERMISSIONS)}'::jsonb"),
        ),
    )
    op.alter_column("api_tokens", "scopes", server_default=None)


def downgrade() -> None:
    op.drop_column("api_tokens", "scopes")
    op.drop_index("ix_refresh_tokens_family_id", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_user_id", table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    # Leads become engineers: the old check allows only three roles.
    op.execute("UPDATE users SET role = 'engineer' WHERE role = 'lead'")
    op.drop_constraint("user_role", "users", type_="check")
    op.create_check_constraint("user_role", "users", _roles("viewer", "engineer", "admin"))
