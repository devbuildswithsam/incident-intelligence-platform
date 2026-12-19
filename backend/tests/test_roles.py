"""Roles and permissions (OPS-86): viewer < engineer < admin, and user management."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.models.audit_event import AuditEvent
from app.models.user import Role, User
from app.services.auth_service import AuthService
from tests.test_auth import PASSWORD, PUBLIC, WRITE, auth_on, sign_in  # noqa: F401  (fixture)

# Writes a viewer may make (they only read, or concern only the viewer).
VIEWER_WRITES = {
    ("POST", "/api/knowledge/search"),
    ("POST", "/api/knowledge/ask"),
    ("POST", "/api/auth/password"),
    ("POST", "/api/auth/tokens"),  # your own API tokens (OPS-88)
    ("DELETE", "/api/auth/tokens/{token_id}"),
}
ADMIN_ONLY = {
    ("GET", "/api/users"),
    ("POST", "/api/users"),
    ("PATCH", "/api/users/{user_id}"),
    ("POST", "/api/users/{user_id}/password"),
    ("POST", "/api/knowledge/reembed"),
    ("DELETE", "/api/documents/{document_id}"),  # IIAPP-3: removes shared knowledge
}


def all_routes(client: TestClient) -> list[tuple[str, str]]:
    return [
        (method.upper(), path)
        for path, operations in client.app.openapi()["paths"].items()
        for method in operations
        if (method.upper(), path) not in PUBLIC
    ]


def call(client: TestClient, method: str, path: str):
    url = "/".join(
        "999999" if part.startswith("{") else part for part in path.split("/")
    )  # unknown IDs: the role check comes first anyway
    return client.request(method, url, headers=WRITE)


def refused_for_role(response) -> bool:
    return response.status_code == 403 and "Your role" in response.json().get("detail", "")


@pytest.fixture
def people(db_session) -> dict[Role, User]:
    service = AuthService(db_session)
    return {role: service.create_user(f"{role.value}@example.com", PASSWORD, role) for role in Role}


def as_role(client: TestClient, role: Role) -> TestClient:
    client.cookies.clear()
    assert sign_in(client, f"{role.value}@example.com").status_code == 200
    return client


@pytest.mark.usefixtures("require_database", "auth_on", "people")
def test_admin_only_routes_are_marked(client):
    assert set(all_routes(client)) >= ADMIN_ONLY | VIEWER_WRITES


@pytest.mark.usefixtures("require_database", "auth_on", "people")
@pytest.mark.parametrize("role", list(Role))
def test_every_route_follows_the_rule(client, role):
    as_role(client, role)
    for method, path in all_routes(client):
        if (method, path) in ADMIN_ONLY:
            needed = Role.ADMIN
        elif method == "GET" or (method, path) in VIEWER_WRITES:
            needed = Role.VIEWER
        else:
            needed = Role.ENGINEER
        allowed = list(Role).index(role) >= list(Role).index(needed)
        response = call(client, method, path)
        assert refused_for_role(response) is not allowed, (
            f"{role} {method} {path}: {response.status_code} {response.text[:120]}"
        )


@pytest.mark.usefixtures("require_database", "auth_on", "people")
def test_a_viewer_reads_but_cant_change(client):
    as_role(client, Role.VIEWER)
    assert client.get("/api/incidents").status_code == 200
    refused = client.post(
        "/api/incidents",
        json={"title": "Card payments failing", "priority": "P2", "affected_system": "POS"},
        headers=WRITE,
    )
    assert refused.status_code == 403
    assert (
        refused.json()["detail"] == "Your role (viewer) can't do this; it needs engineer or higher."
    )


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


# --- the four-eyes rule ----------------------------------------------------------------


@pytest.mark.usefixtures("require_database", "auth_on")
def test_four_eyes_on_actions(client, db_session, people, monkeypatch):
    AuthService(db_session).create_user("second@example.com", PASSWORD, Role.ENGINEER)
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

    monkeypatch.setattr(get_settings(), "require_second_approver", True)
    own = client.post(f"/api/actions/{action_id}/approve", headers=WRITE)
    assert own.status_code == 403 and "another engineer" in own.json()["detail"]

    client.cookies.clear()
    sign_in(client, "second@example.com")
    approved = client.post(f"/api/actions/{action_id}/approve", headers=WRITE)
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "second@example.com"
