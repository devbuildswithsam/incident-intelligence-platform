"""Who may do what: the permission matrix (IIAPP-6, ADR 0026).

Roles grant **permissions**; routes and services ask for a permission, never
for a role. Anything not granted here is denied (deny by default).

    viewer    reads incidents, investigations, the knowledge base
    engineer  + works incidents, runs investigations, drafts and executes
                actions, adds documents, calls tools
    lead      + approves actions, confirms root causes, acts on other
                people's investigations and drafts, runs evaluations
    admin     + manages users and the knowledge index

An API token can do what its owner's role allows **and** its scopes allow
(the intersection), so a CI token with `incident:read` stays read-only even
when its owner is an admin.

Enforced in two places:
- the API: every route declares its permission (`@requires`,
  app/api/security.py); a route without one is refused, and
  tests/test_roles.py fails;
- the services, through `authorize()`: the worker (acting as whoever queued
  the job), scripts and the MCP server follow the same rules.

No FastAPI imports here: the worker and scripts use this module too.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum

from app.models.user import Role


class Permission(StrEnum):
    ACCOUNT_SELF = "account:self"  # your own password and API tokens
    INCIDENT_READ = "incident:read"
    INCIDENT_WRITE = "incident:write"
    INVESTIGATION_RUN = "investigation:run"
    INVESTIGATION_MANAGE = "investigation:manage"  # answer for someone else's investigation
    ROOTCAUSE_CONFIRM = "rootcause:confirm"
    ACTION_CREATE = "action:create"
    ACTION_APPROVE = "action:approve"
    ACTION_EXECUTE = "action:execute"
    KNOWLEDGE_READ = "knowledge:read"
    KNOWLEDGE_WRITE = "knowledge:write"
    KNOWLEDGE_MANAGE = "knowledge:manage"
    TOOL_CALL = "tool:call"
    EVAL_RUN = "eval:run"
    USER_MANAGE = "user:manage"


_VIEWER = frozenset({Permission.ACCOUNT_SELF, Permission.INCIDENT_READ, Permission.KNOWLEDGE_READ})
_ENGINEER = _VIEWER | {
    Permission.INCIDENT_WRITE,
    Permission.INVESTIGATION_RUN,
    Permission.ACTION_CREATE,
    Permission.ACTION_EXECUTE,
    Permission.KNOWLEDGE_WRITE,
    Permission.TOOL_CALL,
}
_LEAD = _ENGINEER | {
    Permission.ROOTCAUSE_CONFIRM,
    Permission.ACTION_APPROVE,
    Permission.INVESTIGATION_MANAGE,
    Permission.EVAL_RUN,
}
_ADMIN = _LEAD | {Permission.USER_MANAGE, Permission.KNOWLEDGE_MANAGE}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: _VIEWER,
    Role.ENGINEER: frozenset(_ENGINEER),
    Role.LEAD: frozenset(_LEAD),
    Role.ADMIN: frozenset(_ADMIN),
}

# What a new API token gets when its owner doesn't choose: read only.
DEFAULT_TOKEN_SCOPES = frozenset({Permission.INCIDENT_READ, Permission.KNOWLEDGE_READ})


def permissions_for(role: Role | str, scopes: Iterable[str] | None = None) -> frozenset[Permission]:
    """A role's permissions, narrowed to `scopes` when given (an API token)."""
    granted = ROLE_PERMISSIONS.get(Role(role), frozenset())
    if scopes is None:
        return granted
    return granted & {Permission(scope) for scope in scopes if scope in _KNOWN}


_KNOWN = frozenset(permission.value for permission in Permission)


# --- who is acting -------------------------------------------------------------------


@dataclass(frozen=True)
class Principal:
    """The signed-in user (or a job's requester) and what they may do."""

    name: str  # the email, also the audit actor
    role: Role
    permissions: frozenset[Permission]

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions


_principal: ContextVar[Principal | None] = ContextVar("ii_principal", default=None)


def current_principal() -> Principal | None:
    """Who is acting, or None: sign-in off, a script, or a system job. Those are
    trusted (whoever can run them already controls the server)."""
    return _principal.get()


def set_principal(principal: Principal | None) -> None:
    _principal.set(principal)


@contextmanager
def acting_principal(principal: Principal | None) -> Iterator[None]:
    token = _principal.set(principal)
    try:
        yield
    finally:
        _principal.reset(token)


def allowed(permission: Permission) -> bool:
    """True when the current principal (or nobody, see above) may do this."""
    principal = current_principal()
    return principal is None or principal.can(permission)
