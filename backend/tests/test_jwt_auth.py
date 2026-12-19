"""JWT sign-in (IIAPP-6, ADR 0026): access tokens, refresh rotation, reuse
detection, revocation; and the permission checks inside services (the
worker, the MCP server, object-level rules)."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import RequestRejected
from app.core.jwt_tokens import InvalidAccessToken, issue_access_token, read_access_token
from app.core.permissions import Permission, Principal, acting_principal, permissions_for
from app.mcp import server as mcp_server
from app.models.audit_event import AuditEvent
from app.models.user import RefreshToken, Role
from app.services.auth_service import AuthService
from app.services.authorization import authorize, principal_for
from tests.test_auth import PASSWORD, WRITE, auth_on, sign_in  # noqa: F401  (fixture)
from tests.test_mcp_server import mcp  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("require_database", "auth_on")

INCIDENT = {"title": "Card payments failing", "priority": "P2", "affected_system": "POS"}


@pytest.fixture
def people(db_session):
    service = AuthService(db_session)
    return {role: service.create_user(f"{role.value}@example.com", PASSWORD, role) for role in Role}


def actions(db_session, *names: str) -> list[str]:
    query = select(AuditEvent.action).where(AuditEvent.action.in_(names)).order_by(AuditEvent.id)
    return list(db_session.scalars(query))


def refresh(client):
    return client.post("/api/auth/refresh", headers=WRITE)


# --- access tokens (no database needed, but cheap) ---------------------------------------


def test_an_access_token_is_signed_short_lived_and_strict():
    settings = get_settings()
    token = issue_access_token(7, "fam1", settings)
    claims = read_access_token(token, settings)
    assert (claims.user_id, claims.family_id) == (7, "fam1")
    lifetime = claims.expires_at - datetime.now(UTC)
    assert timedelta(minutes=14) < lifetime <= timedelta(minutes=15)

    header, payload, signature = token.split(".")
    for bad in (
        f"{header}.{payload}.{signature[:-2]}AA",  # changed signature
        jwt.encode({"sub": "7", "fam": "f", "typ": "access"}, "", algorithm="none"),
        jwt.encode(  # signed with another key
            {
                "sub": "7",
                "fam": "f",
                "typ": "access",
                "iss": "incident-intelligence",
                "iat": datetime.now(UTC),
                "exp": datetime.now(UTC) + timedelta(minutes=5),
            },
            "another key that is long enough to be accepted by PyJWT",
            algorithm="HS256",
        ),  # fmt: skip
        issue_access_token(7, "f", settings, now=datetime.now(UTC) - timedelta(hours=1)),
        "",
    ):
        with pytest.raises(InvalidAccessToken):
            read_access_token(bad, settings)


# --- refresh tokens --------------------------------------------------------------------------


def test_refresh_rotates_both_tokens(client, db_session, people):
    sign_in(client, "engineer@example.com")
    first_access = client.cookies["opspilot_session"]
    first_refresh = client.cookies["opspilot_refresh"]

    renewed = refresh(client)

    assert renewed.status_code == 200 and renewed.json()["email"] == "engineer@example.com"
    assert client.cookies["opspilot_refresh"] != first_refresh
    assert client.cookies["opspilot_session"] != first_access
    rows = db_session.scalars(select(RefreshToken).order_by(RefreshToken.id)).all()
    assert len(rows) == 2 and rows[0].used_at is not None and rows[1].used_at is None
    assert rows[0].family_id == rows[1].family_id
    assert client.get("/api/incidents").status_code == 200
    assert actions(db_session, "user.token_refreshed") == ["user.token_refreshed"]
    # Without the CSRF header the refresh is refused (the cookie flow's rule).
    assert client.post("/api/auth/refresh").status_code == 403


def test_a_reused_refresh_token_revokes_the_whole_sign_in(client, db_session, people):
    sign_in(client, "engineer@example.com")
    stolen = client.cookies["opspilot_refresh"]
    assert refresh(client).status_code == 200  # the user refreshes; `stolen` is used up
    access = client.cookies["opspilot_session"]

    client.cookies.clear()
    client.cookies.set("opspilot_refresh", stolen, path="/api/auth")
    reused = refresh(client)

    assert reused.status_code == 401
    assert actions(db_session, "user.refresh_token_reused") == ["user.refresh_token_reused"]
    client.cookies.clear()
    client.cookies.set("opspilot_session", access, path="/api")
    assert client.get("/api/incidents").status_code == 401  # the user's sign-in ended too


def test_signing_out_revokes_even_a_copied_access_token(client, people):
    sign_in(client, "engineer@example.com")
    copied = {"Authorization": f"Bearer {client.cookies['opspilot_session']}"}
    assert client.get("/api/incidents", headers=copied).status_code == 200

    assert client.post("/api/auth/logout").status_code == 204

    assert client.get("/api/incidents", headers=copied).status_code == 401
    assert refresh(client).status_code == 401


def test_a_password_change_ends_every_sign_in(client, db_session, people):
    sign_in(client, "engineer@example.com")
    other_device = client.cookies["opspilot_session"]
    sign_in(client, "engineer@example.com")
    changed = client.post(
        "/api/auth/password",
        json={"current_password": PASSWORD, "new_password": "a brand new password 7"},
        headers=WRITE,
    )
    assert changed.status_code == 204
    bearer = {"Authorization": f"Bearer {other_device}"}
    assert client.get("/api/incidents", headers=bearer).status_code == 401


def test_a_role_change_applies_to_the_next_request(client, db_session, people):
    sign_in(client, "viewer@example.com")
    assert client.post("/api/incidents", json=INCIDENT, headers=WRITE).status_code == 403
    people[Role.VIEWER].role = Role.ENGINEER
    db_session.flush()
    assert client.post("/api/incidents", json=INCIDENT, headers=WRITE).status_code == 201


def test_failed_sign_ins_are_audited(client, db_session, people):
    assert sign_in(client, "engineer@example.com", "wrong wrong wrong").status_code == 401
    assert sign_in(client, "nobody@example.com").status_code == 401
    events = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "user.sign_in_failed")
    ).all()
    assert [e.entity_id for e in events] == [str(people[Role.ENGINEER].id), "nobody@example.com"]


# --- the service layer -----------------------------------------------------------------------


def test_services_check_permissions_without_the_api(db_session, people):
    """A script or job acting as a viewer can't approve or manage users."""
    viewer = principal_for(db_session, "viewer@example.com")
    assert viewer is not None and Permission.INCIDENT_WRITE not in viewer.permissions
    with acting_principal(viewer), pytest.raises(RequestRejected) as denied:
        AuthService(db_session).create_user("x@example.com", PASSWORD, Role.ADMIN)
    assert denied.value.status_code == 403 and "user:manage" in denied.value.message
    assert actions(db_session, "permission.denied") == ["permission.denied"]

    # Nobody acting (a script run by the operator, or sign-in off): trusted.
    authorize(db_session, Permission.USER_MANAGE, "test")
    # A job requested by a deactivated user may do nothing.
    people[Role.ADMIN].is_active = False
    db_session.flush()
    assert principal_for(db_session, "admin@example.com").permissions == frozenset()
    assert principal_for(db_session, "opspilot-ai") is None  # a system actor


def test_only_the_requester_or_a_lead_answers_an_investigation(client, db_session, people):
    from app.services.investigation_service import InvestigationService

    sign_in(client, "engineer@example.com")
    incident = client.post("/api/incidents", json=INCIDENT, headers=WRITE).json()
    started = client.post(f"/api/incidents/{incident['id']}/investigations", headers=WRITE)
    investigation_id = started.json()["id"]

    other = AuthService(db_session).create_user("eve@example.com", PASSWORD, Role.ENGINEER)
    engineer = Principal(other.email, Role.ENGINEER, permissions_for(Role.ENGINEER))
    with acting_principal(engineer), pytest.raises(RequestRejected) as denied:
        InvestigationService(db_session).answer(investigation_id, "continue")
    assert denied.value.status_code == 403 and "investigation:manage" in denied.value.message

    lead = principal_for(db_session, "lead@example.com")
    with acting_principal(lead), pytest.raises(RequestRejected) as not_waiting:
        InvestigationService(db_session).answer(investigation_id, "continue")
    assert not_waiting.value.status_code == 409  # allowed; it just isn't waiting


def test_mcp_tools_follow_the_tokens_scopes(mcp, monkeypatch):  # noqa: F811
    incidents_only = Principal(
        "ana@example.com", Role.ENGINEER, permissions_for(Role.ENGINEER, ["incident:read"])
    )
    monkeypatch.setattr(mcp_server, "_principal", lambda ctx: incidents_only)

    is_error, _ = mcp("search_incidents", {"query": "anything"})
    assert is_error is False
    is_error, message = mcp("search_knowledge", {"query": "tls"})
    assert is_error is True and "knowledge:read" in message


def test_the_mcp_token_check_carries_the_scopes(db_session, monkeypatch, people):
    monkeypatch.setattr(mcp_server, "open_session", lambda: nullcontext(db_session))
    _, secret = AuthService(db_session).create_api_token(
        people[Role.LEAD], "agent", 30, ["incident:read"]
    )
    principal = mcp_server._token_principal(secret)
    assert principal.name == "lead@example.com"
    assert principal.permissions == {Permission.INCIDENT_READ}
    assert mcp_server._token_principal("opk_" + "x" * 43) is None
