"""Users and sign-in (OPS-85, IIAPP-6): passwords, sign-ins, the check in front of every route.

JWT access tokens, refresh rotation and reuse detection: tests/test_jwt_auth.py."""

import io
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import passwords
from app.core.config import Settings, get_settings
from app.core.request_context import acting_as, current_actor
from app.models.audit_event import AuditEvent
from app.models.job import Job
from app.models.user import RefreshToken, Role, User
from app.scripts import users as users_script
from app.services.auth_service import AuthService, hash_token, limiter
from tests.test_log_upload import api, upload, upload_dir  # noqa: F401  (fixtures)

PASSWORD = "correct horse battery 42"
WRITE = {"X-Requested-With": "OpsPilot"}
# The routes anyone may call. Adding to this list needs a good reason.
PUBLIC = {
    ("GET", "/api/health"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/refresh"),  # the refresh cookie is the credential (IIAPP-6)
    ("POST", "/api/auth/logout"),
    ("GET", "/api/auth/me"),
    ("POST", "/api/integrations/grafana/webhook"),  # guarded by its own secret
    ("GET", "/api/metrics"),  # its own check: admin or METRICS_TOKEN (OPS-91)
}


@pytest.fixture
def auth_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_enabled", True)
    limiter.clear()
    yield
    limiter.clear()


@pytest.fixture
def engineer(db_session) -> User:
    return AuthService(db_session).create_user("Ana@Example.com", PASSWORD, Role.ENGINEER, "Ana")


def sign_in(client: TestClient, email: str = "ana@example.com", password: str = PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


# --- passwords (no database) ---------------------------------------------------------


def test_passwords_are_salted_hashes():
    first, second = passwords.hash_password(PASSWORD), passwords.hash_password(PASSWORD)
    assert first != second and PASSWORD not in first
    assert first.startswith("scrypt$16384$8$1$")
    assert passwords.verify_password(PASSWORD, first)
    assert not passwords.verify_password(PASSWORD + "x", first)
    for broken in ("", "plain", "scrypt$1$2", "md5$a$b$c$d$e", "scrypt$x$8$1$AA==$AA=="):
        assert not passwords.verify_password(PASSWORD, broken)


def test_password_strength():
    assert "12 characters" in (passwords.check_strength("short") or "")
    assert passwords.check_strength("aaaaaaaaaaaaaaa") == "Use more different characters."
    assert passwords.check_strength(PASSWORD) is None


def test_the_actor_comes_from_the_context():
    assert current_actor() == get_settings().audit_default_actor
    with acting_as("ana@example.com"):
        assert current_actor() == "ana@example.com"
    assert current_actor() == get_settings().audit_default_actor


# --- auth off: as before ------------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_with_auth_off_everything_is_open(client):
    assert client.get("/api/incidents").status_code == 200
    assert client.get("/api/auth/me").json() == {
        "auth_enabled": False,
        "user": None,
        "needs_first_admin": False,
    }
    assert sign_in(client).status_code == 404


# --- auth on ---------------------------------------------------------------------------


def test_sign_in_is_on_by_default():
    assert Settings.model_fields["auth_enabled"].default is True


@pytest.mark.usefixtures("require_database", "auth_on")
def test_a_fresh_install_says_it_needs_a_first_admin(client, db_session):
    assert client.get("/api/auth/me").json() == {
        "auth_enabled": True,
        "user": None,
        "needs_first_admin": True,
    }
    AuthService(db_session).create_user("first@example.com", PASSWORD, Role.ADMIN)
    assert client.get("/api/auth/me").json()["needs_first_admin"] is False


@pytest.mark.usefixtures("require_database", "auth_on")
def test_every_route_but_the_public_ones_needs_a_sign_in(client):
    # Every route in the OpenAPI schema (all /api routes are in it).
    routes = [
        (method.upper(), path)
        for path, operations in client.app.openapi()["paths"].items()
        for method in operations
    ]
    assert set(routes) >= PUBLIC
    for method, path in routes:
        if (method, path) in PUBLIC:
            continue
        url = path.replace("{", "").replace("}", "")  # {incident_id} -> incident_id
        url = "/".join("1" if part.endswith("_id") or part == "id" else part
                       for part in url.split("/"))  # fmt: skip
        response = client.request(method, url, headers=WRITE)
        assert response.status_code == 401, f"{method} {path} answered {response.status_code}"
        assert response.json() == {"detail": "Sign in first."}


@pytest.mark.usefixtures("require_database", "auth_on")
def test_sign_in_sets_a_safe_cookie_and_opens_the_api(client, db_session, engineer):
    assert client.get("/api/incidents").status_code == 401

    response = sign_in(client, "  ANA@example.com ")
    assert response.status_code == 200
    assert response.json() == {
        "id": engineer.id,
        "email": "ana@example.com",
        "display_name": "Ana",
        "role": "engineer",
    }
    cookies = response.headers.get_list("set-cookie")
    access = next(c for c in cookies if c.startswith("opspilot_session="))
    refresh = next(c for c in cookies if c.startswith("opspilot_refresh="))
    assert "HttpOnly" in access and "SameSite=strict" in access and "Path=/api;" in access
    assert "HttpOnly" in refresh and "SameSite=strict" in refresh and "Path=/api/auth" in refresh
    assert client.cookies["opspilot_session"].count(".") == 2  # a JWT
    stored = db_session.scalars(select(RefreshToken)).all()
    # only the refresh token's hash is stored
    assert [s.token_hash for s in stored] == [hash_token(client.cookies["opspilot_refresh"])]

    assert client.get("/api/incidents").status_code == 200
    assert client.get("/api/auth/me").json()["user"]["email"] == "ana@example.com"


@pytest.mark.usefixtures("require_database", "auth_on")
def test_writes_need_the_csrf_header_and_are_audited_as_the_user(client, db_session, engineer):
    sign_in(client)
    body = {"title": "Card payments failing", "priority": "P2", "affected_system": "POS"}
    refused = client.post("/api/incidents", json=body)
    assert refused.status_code == 403 and "X-Requested-With" in refused.json()["detail"]

    created = client.post("/api/incidents", json=body, headers=WRITE)
    assert created.status_code == 201
    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.entity_type == "incident")
        .where(AuditEvent.entity_id == str(created.json()["id"]))
    ).one()
    assert event.actor == "ana@example.com"
    assert current_actor() == get_settings().audit_default_actor  # nothing leaked out


@pytest.mark.usefixtures("require_database", "auth_on")
def test_wrong_email_and_wrong_password_look_the_same(client, engineer):
    wrong_password = sign_in(client, password="not the password 1")
    unknown = sign_in(client, email="nobody@example.com")
    assert wrong_password.status_code == unknown.status_code == 401
    assert wrong_password.json() == unknown.json() == {"detail": "Wrong email or password."}
    assert "set-cookie" not in wrong_password.headers


@pytest.mark.usefixtures("require_database", "auth_on")
def test_repeated_failures_are_slowed_down(client, engineer):
    for _ in range(get_settings().auth_max_failed_logins):
        assert sign_in(client, password="guess guess guess").status_code == 401
    blocked = sign_in(client)  # even the right password, for now
    assert blocked.status_code == 429 and "Too many" in blocked.json()["detail"]


@pytest.mark.usefixtures("require_database", "auth_on")
def test_sign_out_ends_the_session(client, db_session, engineer):
    sign_in(client)
    token = client.cookies["opspilot_session"]
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").json() == {
        "auth_enabled": True,
        "user": None,
        "needs_first_admin": False,
    }
    client.cookies.set("opspilot_session", token, path="/api")  # replaying the old cookie
    assert client.get("/api/incidents").status_code == 401
    actions = db_session.scalars(
        select(AuditEvent.action).where(AuditEvent.entity_type == "user").order_by(AuditEvent.id)
    ).all()
    assert actions == ["user.created", "user.signed_in", "user.signed_out"]


@pytest.mark.usefixtures("require_database", "auth_on")
def test_expired_sessions_and_inactive_users_are_refused(client, db_session, engineer):
    sign_in(client)
    refresh = db_session.scalars(select(RefreshToken)).one()
    refresh.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.flush()
    assert client.get("/api/incidents").status_code == 401

    sign_in(client)
    engineer.is_active = False
    db_session.flush()
    assert client.get("/api/incidents").status_code == 401
    assert sign_in(client).status_code == 401  # and can't sign in again


@pytest.mark.usefixtures("require_database", "auth_on")
def test_jobs_remember_who_queued_them(api, db_session, engineer):  # noqa: F811
    sign_in(api)
    api.headers.update(WRITE)
    body = {"title": "Card payments failing", "priority": "P3", "affected_system": "POS"}
    incident = api.post("/api/incidents", json=body).json()
    assert (
        upload(api, incident["id"], "app.log", b"2026-11-28 10:00:00 ERROR boom\n").status_code
        == 201
    )
    job = db_session.scalars(select(Job).where(Job.incident_id == incident["id"])).one()
    assert job.requested_by == "ana@example.com"


# --- the first admin and the CLI ----------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_the_first_admin_comes_from_settings_once(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "opspilot_admin_email", "admin@example.com")
    monkeypatch.setattr(settings, "opspilot_admin_password", None)
    service = AuthService(db_session)
    assert service.bootstrap_admin() is None  # auth off

    from pydantic import SecretStr

    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "opspilot_admin_password", SecretStr(PASSWORD))
    if db_session.scalar(select(User).limit(1)) is None:
        admin = service.bootstrap_admin()
        assert admin is not None and admin.role == Role.ADMIN
    assert service.bootstrap_admin() is None  # never twice


@pytest.mark.usefixtures("require_database")
def test_the_cli_creates_and_lists_users(db_session, monkeypatch, capsys):
    monkeypatch.setattr(users_script, "get_sessionmaker", lambda: lambda: nullcontext(db_session))
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert (
        users_script.main(["create", "ops@example.com", "--role", "admin", "--password-stdin"]) == 0
    )
    monkeypatch.setattr("sys.stdin", io.StringIO("weak\n"))
    assert users_script.main(["create", "two@example.com", "--password-stdin"]) == 2
    assert users_script.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "Created admin ops@example.com" in out and "12 characters" in out
    assert "ops@example.com" in out.splitlines()[-2] or "ops@example.com" in out
    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "user.created").order_by(AuditEvent.id.desc())
    ).first()
    assert event is not None and event.actor == "cli"
    assert "password_hash" not in (event.after or {})
