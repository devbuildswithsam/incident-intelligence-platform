"""Roles and permissions (OPS-86; IIAPP-6, ADR 0026): the permission matrix on
every route, allowed and denied cases for each role, user management, and
separation of duties."""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.routing import Mount

from app.api.security import NO_RULE, required_permission
from app.core.permissions import ROLE_PERMISSIONS, Permission
from app.models.audit_event import AuditEvent
from app.models.user import Role, User
from app.services.auth_service import AuthService
from tests.test_auth import PASSWORD, PUBLIC, WRITE, auth_on, sign_in  # noqa: F401  (fixture)

# The sensitive routes, spelled out: who may call them is part of the security
# design (docs/security.md), so a change here must be deliberate.
EXPECTED = {
    ("GET", "/api/users"): Permission.USER_MANAGE,
    ("POST", "/api/users"): Permission.USER_MANAGE,
    ("PATCH", "/api/users/{user_id}"): Permission.USER_MANAGE,
    ("POST", "/api/users/{user_id}/password"): Permission.USER_MANAGE,
    ("POST", "/api/knowledge/reembed"): Permission.KNOWLEDGE_MANAGE,
    ("DELETE", "/api/documents/{document_id}"): Permission.KNOWLEDGE_MANAGE,
    ("POST", "/api/actions/{action_id}/approve"): Permission.ACTION_APPROVE,
    ("POST", "/api/actions/{action_id}/reject"): Permission.ACTION_APPROVE,
    ("POST", "/api/actions/{action_id}/execute"): Permission.ACTION_EXECUTE,
    ("PATCH", "/api/root-causes/{root_cause_id}/status"): Permission.ROOTCAUSE_CONFIRM,
    ("POST", "/api/incidents/{incident_id}/investigations"): Permission.INVESTIGATION_RUN,
    ("POST", "/api/mcp/calls"): Permission.TOOL_CALL,
    ("POST", "/api/knowledge/search"): Permission.KNOWLEDGE_READ,
    ("POST", "/api/knowledge/ask"): Permission.KNOWLEDGE_READ,
    ("POST", "/api/auth/tokens"): Permission.ACCOUNT_SELF,
    ("POST", "/api/incidents"): Permission.INCIDENT_WRITE,
    ("GET", "/api/incidents"): Permission.INCIDENT_READ,
    ("GET", "/api/evaluation/comparison"): Permission.EVAL_RUN,
    ("GET", "/api/evaluation/runs"): Permission.EVAL_RUN,
    ("GET", "/api/evaluation/runs/{run_id}"): Permission.EVAL_RUN,
}


def _walk(routes, prefix: str = ""):
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
        elif isinstance(route, Mount):
            yield from _walk(route.routes, prefix + route.path)
        elif hasattr(route, "original_router"):  # app.include_router(..., prefix="/api")
            yield from _walk(route.original_router.routes, prefix + "/api")


def api_routes(client: TestClient) -> list[tuple[str, str, APIRoute]]:
    routes = [
        (method, path, route)
        for path, route in _walk(client.app.routes)
        for method in sorted(route.methods)
        if (method, path) not in PUBLIC
    ]
    # Every documented route was found (and nothing else).
    documented = {
        (method.upper(), path)
        for path, operations in client.app.openapi()["paths"].items()
        for method in operations
    } - PUBLIC
    assert {(m, p) for m, p, _ in routes} == documented
    return routes


def call(client: TestClient, method: str, path: str):
    url = "/".join(
        "999999" if part.startswith("{") else part for part in path.split("/")
    )  # unknown IDs: the permission check comes first anyway
    return client.request(method, url, headers=WRITE)


def refused(response) -> bool:
    return response.status_code == 403 and "permission" in response.json().get("detail", "")


@pytest.fixture
def people(db_session) -> dict[Role, User]:
    service = AuthService(db_session)
    return {role: service.create_user(f"{role.value}@example.com", PASSWORD, role) for role in Role}


def as_role(client: TestClient, role: Role) -> TestClient:
    client.cookies.clear()
    assert sign_in(client, f"{role.value}@example.com").status_code == 200
    return client


def test_every_route_declares_a_permission(client):
    """The route-coverage test (brief 7.3): a new route without @requires fails here."""
    missing = [
        f"{method} {path}"
        for method, path, route in api_routes(client)
        if required_permission(route.endpoint) is None
    ]
    assert missing == [], f"Routes without a permission: {missing}"
    declared = {(m, p): required_permission(r.endpoint) for m, p, r in api_routes(client)}
    for key, permission in EXPECTED.items():
        assert declared.get(key) == permission, key


def test_the_matrix_grows_with_the_role():
    viewer, engineer, lead, admin = (ROLE_PERMISSIONS[r] for r in Role)
    assert viewer < engineer < lead < admin
    assert Permission.USER_MANAGE in admin and Permission.USER_MANAGE not in lead
    assert Permission.ACTION_APPROVE in lead and Permission.ACTION_APPROVE not in engineer
    assert Permission.ROOTCAUSE_CONFIRM in lead and Permission.ROOTCAUSE_CONFIRM not in engineer
    assert Permission.INCIDENT_WRITE not in viewer
    assert all(p in admin for p in Permission)  # nothing exists that nobody may do


@pytest.mark.usefixtures("require_database", "auth_on", "people")
@pytest.mark.parametrize("role", list(Role))
def test_every_route_allows_exactly_its_roles(client, role):
    """Allowed and denied cases for every route and every role."""
    as_role(client, role)
    for method, path, route in api_routes(client):
        allowed = required_permission(route.endpoint) in ROLE_PERMISSIONS[role]
        response = call(client, method, path)
        assert refused(response) is not allowed, (
            f"{role} {method} {path}: {response.status_code} {response.text[:120]}"
        )


@pytest.mark.usefixtures("require_database", "auth_on", "people")
def test_a_viewer_reads_but_cant_change_and_the_refusal_is_audited(client, db_session):
    as_role(client, Role.VIEWER)
    assert client.get("/api/incidents").status_code == 200
    denied = client.post(
        "/api/incidents",
        json={"title": "Card payments failing", "priority": "P2", "affected_system": "POS"},
        headers=WRITE,
    )
    assert denied.status_code == 403
    assert denied.json()["detail"] == (
        "You don't have the permission incident:write (your role: viewer)."
    )
    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "permission.denied")
    ).one()
    assert (event.actor, event.entity_id, event.note) == (
        "viewer@example.com",
        "incident:write",
        "POST /api/incidents",
    )


@pytest.mark.usefixtures("require_database", "auth_on", "people")
def test_a_route_without_a_rule_is_refused_for_everyone(client):
    from app.api.security import public  # noqa: F401  (the other marker)

    @client.app.get("/api/test-no-rule")
    def no_rule() -> dict:  # pragma: no cover  (never reached)
        return {}

    as_role(client, Role.ADMIN)
    response = client.get("/api/test-no-rule")
    assert response.status_code == 403 and response.json()["detail"] == NO_RULE


# --- user management ------------------------------------------------------------------


@pytest.mark.usefixtures("require_database", "auth_on")
def test_an_admin_manages_users(client, db_session, people):
    as_role(client, Role.ADMIN)
    listed = client.get("/api/users").json()
    assert {u["email"] for u in listed} >= {"viewer@example.com", "admin@example.com"}
    assert all("password_hash" not in u for u in listed)

    created = client.post(
        "/api/users",
        json={"email": "Lee@Example.com", "role": "viewer", "password": PASSWORD},
        headers=WRITE,
    )
    assert created.status_code == 201 and created.json()["email"] == "lee@example.com"
    duplicate = client.post(
        "/api/users", json={"email": "lee@example.com", "password": PASSWORD}, headers=WRITE
    )
    assert duplicate.status_code == 409
    weak = client.post("/api/users", json={"email": "x@example.com", "password": "short"},
                       headers=WRITE)  # fmt: skip
    assert weak.status_code == 422

    lee = created.json()["id"]
    promoted = client.patch(f"/api/users/{lee}", json={"role": "engineer"}, headers=WRITE)
    assert promoted.json()["role"] == "engineer"
    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.entity_type == "user", AuditEvent.entity_id == str(lee))
        .order_by(AuditEvent.id.desc())
    ).first()
    assert event.action == "user.updated" and event.actor == "admin@example.com"
    assert event.before == {"role": "viewer"} and event.after == {"role": "engineer"}


@pytest.mark.usefixtures("require_database", "auth_on")
def test_deactivating_ends_sessions_and_role_changes_apply_at_once(db_session, people):
    from app.db.session import get_db
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as admin, TestClient(app) as viewer:
        as_role(admin, Role.ADMIN)
        as_role(viewer, Role.VIEWER)
        target = people[Role.VIEWER].id
        assert viewer.get("/api/users").status_code == 403

        admin.patch(f"/api/users/{target}", json={"role": "admin"}, headers=WRITE)
        assert viewer.get("/api/users").status_code == 200  # the new role, no new sign-in

        admin.patch(f"/api/users/{target}", json={"is_active": False}, headers=WRITE)
        assert viewer.get("/api/incidents").status_code == 401


@pytest.mark.usefixtures("require_database", "auth_on")
def test_the_last_admin_stays(client, people):
    as_role(client, Role.ADMIN)
    me = people[Role.ADMIN].id
    for change in ({"role": "engineer"}, {"is_active": False}):
        response = client.patch(f"/api/users/{me}", json=change, headers=WRITE)
        assert response.status_code == 409 and "last active admin" in response.json()["detail"]
    client.patch(f"/api/users/{people[Role.ENGINEER].id}", json={"role": "admin"}, headers=WRITE)
    assert client.patch(f"/api/users/{me}", json={"role": "engineer"},
                        headers=WRITE).status_code == 200  # fmt: skip


@pytest.mark.usefixtures("require_database", "auth_on")
def test_passwords_set_by_an_admin_and_changed_by_yourself(client, people):
    as_role(client, Role.ADMIN)
    engineer = people[Role.ENGINEER].id
    new = "a brand new password 7"
    assert client.post(f"/api/users/{engineer}/password", json={"password": new},
                       headers=WRITE).status_code == 204  # fmt: skip
    client.cookies.clear()
    assert sign_in(client, "engineer@example.com").status_code == 401  # old password
    assert sign_in(client, "engineer@example.com", new).status_code == 200

    wrong = client.post(
        "/api/auth/password",
        json={"current_password": "not it at all", "new_password": PASSWORD},
        headers=WRITE,
    )
    assert wrong.status_code == 403
    changed = client.post(
        "/api/auth/password",
        json={"current_password": new, "new_password": PASSWORD},
        headers=WRITE,
    )
    assert changed.status_code == 204
    assert client.get("/api/incidents").status_code == 401  # signed out everywhere
    assert sign_in(client, "engineer@example.com").status_code == 200


# --- separation of duties ----------------------------------------------------------------


@pytest.mark.usefixtures("require_database", "auth_on")
def test_separation_of_duties_on_actions(client, db_session, people):
    as_role(client, Role.ENGINEER)
    incident = client.post(
        "/api/incidents",
        json={"title": "Card payments failing", "priority": "P2", "affected_system": "POS"},
        headers=WRITE,
    ).json()
    action = client.post(
        f"/api/incidents/{incident['id']}/actions",
        json={"type": "work_note", "payload": {"text": "Rolled back the release."}},
        headers=WRITE,
    )
    assert action.status_code == 201, action.text
    action_id = action.json()["id"]
    assert action.json()["created_by"] == "engineer@example.com"

    # An engineer may not approve at all; a lead may, but not their own draft.
    engineer_try = client.post(f"/api/actions/{action_id}/approve", headers=WRITE)
    assert engineer_try.status_code == 403 and "action:approve" in engineer_try.json()["detail"]

    as_role(client, Role.LEAD)
    own_draft = client.post(
        f"/api/incidents/{incident['id']}/actions",
        json={"type": "work_note", "payload": {"text": "Restarted the pool."}},
        headers=WRITE,
    ).json()
    own = client.post(f"/api/actions/{own_draft['id']}/approve", headers=WRITE)
    assert own.status_code == 403 and "separation of duties" in own.json()["detail"]

    approved = client.post(f"/api/actions/{action_id}/approve", headers=WRITE)
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "lead@example.com"
