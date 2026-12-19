"""Permission checks inside services (IIAPP-6, ADR 0026).

The API checks every route's permission before the route runs. Services check
again for what matters most, so the same rules hold when the worker runs a
job (as whoever queued it), and for scripts and the MCP server:

    authorize(session, Permission.ACTION_APPROVE, "approve action 12")

With nobody acting (sign-in off, a script, a system job) the check passes:
whoever runs those already controls the server. A refusal is audited and
answered with 403.
"""

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import RequestRejected
from app.core.permissions import Permission, Principal, current_principal, permissions_for
from app.models.user import Role
from app.repositories.user_repository import UserRepository
from app.services.audit_service import AuditService


def authorize(session: Session, permission: Permission, what: str) -> None:
    """Raise 403 (audited) unless the acting principal has `permission`."""
    principal = current_principal()
    if principal is None or principal.can(permission):
        return
    AuditService(session, actor=principal.name).record(
        action="permission.denied",
        entity_type="permission",
        entity_id=permission.value,
        note=what[:500],
    )
    session.commit()
    raise RequestRejected(
        403,
        f"You don't have the permission {permission.value} to {what} "
        f"(your role: {principal.role.value}).",
    )


def principal_for(
    session: Session, actor: str | None, scopes: list[str] | None = None
) -> Principal | None:
    """The principal a background job acts as: the user who queued it, with
    their current role (IIAPP-6), narrowed to the permissions they had when
    they queued it (`scopes`, e.g. an API token's; IIAPP-7). A system actor
    (no such user, or sign-in off) is trusted; a deactivated user may do
    nothing."""
    if not actor or not get_settings().auth_enabled:
        return None
    user = UserRepository(session).by_email(actor)
    if user is None:
        return None
    role = Role(user.role)
    granted = permissions_for(role, scopes) if user.is_active else frozenset()
    return Principal(user.email, role, granted)
