"""Security: ways around the sign-in check (OPS-89).

`tests/test_auth.py` and `tests/test_roles.py` show the check works for
normal requests. These tests try the tricks: forged or tampered credentials,
credentials in the wrong place, other spellings of a path, other HTTP methods
and "method override" headers. Each must end in a refusal, never in data.
"""

import pytest
from fastapi.testclient import TestClient

from app.models.user import Role
from app.services.auth_service import AuthService
from tests.test_auth import PASSWORD, WRITE, auth_on, engineer, sign_in  # noqa: F401  (fixtures)

pytestmark = pytest.mark.usefixtures("require_database", "auth_on")

INCIDENT = {"title": "Card payments failing", "priority": "P2", "affected_system": "POS"}


def make_token(db_session, user) -> str:
    return AuthService(db_session).create_api_token(user, "ci")[1]


def test_forged_and_tampered_session_cookies_are_refused(client: TestClient, engineer):  # noqa: F811
    sign_in(client)
    real = client.cookies["opspilot_session"]
    for value in ("", "x", "null", real[:-1], real + "a", real.upper(), "A" * 4000):
        client.cookies.clear()
        response = client.get("/api/incidents", headers={"Cookie": f"opspilot_session={value}"})
        assert response.status_code == 401, value
    client.cookies.clear()  # the real one still works (so the refusals mean something)
    ok = client.get("/api/incidents", headers={"Cookie": f"opspilot_session={real}"})
    assert ok.status_code == 200


def test_credentials_are_only_accepted_where_they_belong(client: TestClient, db_session, engineer):  # noqa: F811
    token = make_token(db_session, engineer)
    # Never from the query string (it ends up in proxy and browser logs)...
    for name in ("token", "access_token", "api_key", "opspilot_session"):
        assert client.get(f"/api/incidents?{name}={token}").status_code == 401, name
    # ...nor from look-alike headers or other schemes.
    for headers in (
        {"X-Api-Key": token},
        {"Authorization": token},
        {"Authorization": f"Basic {token}"},
        {"Authorization": f"Token {token}"},
        {"Cookie": f"session={token}"},
    ):
        assert client.get("/api/incidents", headers=headers).status_code == 401, headers
    # The real place works (so the refusals above aren't a broken token).
    ok = client.get("/api/incidents", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200


def test_a_bad_token_is_not_rescued_by_a_good_cookie(client: TestClient, engineer):  # noqa: F811
    sign_in(client)
    for bad in ("", "opk_", "opk_wrong", "Bearer opk_x"):
        response = client.get("/api/incidents", headers={"Authorization": f"Bearer {bad}"})
        assert response.status_code == 401, bad


def test_revoked_tokens_and_tokens_of_disabled_users_stop_working(
    client: TestClient,
    db_session,
    engineer,  # noqa: F811
):
    auth = AuthService(db_session)
    row, token = auth.create_api_token(engineer, "ci")
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/incidents", headers=headers).status_code == 200
    auth.revoke_api_token(engineer, row.id)
    assert client.get("/api/incidents", headers=headers).status_code == 401

    _, second = auth.create_api_token(engineer, "ci-2")
    engineer.is_active = False
    db_session.commit()
    assert (
        client.get("/api/incidents", headers={"Authorization": f"Bearer {second}"}).status_code
        == 401
    )


@pytest.mark.parametrize(
    "path",
    [
        "/api/incidents/",
        "/api//incidents",
        "/api/./incidents",
        "/api/x/../incidents",
        "/API/incidents",
        "/api/incidents%2F",
        "/api/incidents?",
        "/api/incidents#x",
        "/api/health/../incidents",
        "/api/auth/me/../../incidents",
    ],
)
def test_other_spellings_of_a_path_give_no_data(client: TestClient, path):
    response = client.get(path, follow_redirects=False)
    # Refused, not found, or a redirect to the real path (which is protected).
    assert response.status_code in (401, 404, 307, 308), (path, response.status_code)
    assert response.status_code != 200


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "TRACE", "PROPFIND"])
def test_other_methods_give_no_data(client: TestClient, method):
    response = client.request(method, "/api/incidents")
    assert response.status_code in (401, 405), (method, response.status_code)
    assert not response.content or b"Card payments" not in response.content


def test_method_override_headers_are_ignored(client: TestClient, db_session):
    viewer = AuthService(db_session).create_user("vic@example.com", PASSWORD, Role.VIEWER, "Vic")
    sign_in(client, "vic@example.com")
    override = {
        "X-HTTP-Method-Override": "GET",
        "X-HTTP-Method": "GET",
        "X-Method-Override": "GET",
    }
    # A viewer's write is still a write, whatever the headers say.
    response = client.post("/api/incidents", json=INCIDENT, headers={**WRITE, **override})
    assert response.status_code == 403
    # And a session write without the CSRF header is still refused.
    client.cookies.clear()
    sign_in(client, "vic@example.com")
    assert client.post("/api/incidents", json=INCIDENT, headers=override).status_code == 403
    assert viewer.role == Role.VIEWER


def test_a_spoofed_identity_header_changes_nothing(client: TestClient):
    for headers in (
        {"X-Forwarded-User": "admin@example.com"},
        {"X-Remote-User": "admin@example.com"},
        {"X-Real-IP": "127.0.0.1"},
        {"X-Forwarded-For": "127.0.0.1"},
    ):
        assert client.get("/api/incidents", headers=headers).status_code == 401, headers
