"""Personal API tokens (OPS-88): Bearer tokens for scripts, CI and MCP clients."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.mcp import server as mcp_server
from app.models.audit_event import AuditEvent
from app.models.user import ApiToken, Role, User
from app.services.auth_service import AuthService, hash_token
from tests.test_auth import PASSWORD, WRITE, auth_on, sign_in  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("require_database", "auth_on")

INCIDENT = {"title": "Token test incident", "priority": "P3", "affected_system": "Order API"}


@pytest.fixture
def ana(db_session) -> User:
    return AuthService(db_session).create_user("ana@example.com", PASSWORD, Role.ENGINEER, "Ana")


@pytest.fixture
def vic(db_session) -> User:
    return AuthService(db_session).create_user("vic@example.com", PASSWORD, Role.VIEWER, "Vic")


def new_token(client: TestClient, email: str, **body) -> dict:
    """Sign in with the browser flow and create a token; returns the API's answer."""
    assert sign_in(client, email).status_code == 200
    response = client.post("/api/auth/tokens", json={"name": "CI", **body}, headers=WRITE)
    assert response.status_code == 201, response.text
    client.cookies.clear()  # from here on, only the token
    return response.json()


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_a_token_acts_as_its_owner_and_is_stored_only_as_a_hash(client, db_session, ana):
    created = new_token(client, "ana@example.com", scopes=["incident:read", "incident:write"])
    secret = created["token"]
    assert secret.startswith("opk_") and len(secret) > 40
    assert created["prefix"] == secret[:8]
    assert created["active"] is True
    assert created["expires_at"] is not None  # 90 days unless asked otherwise
    assert created["scopes"] == ["incident:read", "incident:write"]

    # Reads and writes work; a write needs no CSRF header (there's no cookie).
    assert client.get("/api/incidents", headers=bearer(secret)).status_code == 200
    response = client.post("/api/incidents", json=INCIDENT, headers=bearer(secret))
    assert response.status_code == 201
    event = db_session.scalars(
        select(AuditEvent).where(
            AuditEvent.entity_type == "incident",
            AuditEvent.entity_id == str(response.json()["id"]),
        )
    ).first()
    assert event.actor == "ana@example.com"

    # Only the hash is stored; the token is in no table or audit event.
    row = db_session.scalars(select(ApiToken)).one()
    assert row.token_hash == hash_token(secret)
    events = db_session.scalars(select(AuditEvent)).all()
    assert all(secret not in repr((e.before, e.after, e.note)) for e in events)
    assert "api_token.created" in {e.action for e in events}
    assert secret not in repr(row)


def test_the_token_has_the_owners_role(client, vic):
    secret = new_token(client, "vic@example.com")["token"]
    assert client.get("/api/incidents", headers=bearer(secret)).status_code == 200
    refused = client.post("/api/incidents", json=INCIDENT, headers=bearer(secret))
    assert refused.status_code == 403
    assert "viewer" in refused.json()["detail"]


def test_scopes_narrow_a_token_and_default_to_read_only(client, ana):
    """IIAPP-6: an engineer's default token reads; it can't write until a scope says so."""
    read_only = new_token(client, "ana@example.com")
    assert read_only["scopes"] == ["incident:read", "knowledge:read"]
    secret = read_only["token"]
    assert client.get("/api/incidents", headers=bearer(secret)).status_code == 200
    refused = client.post("/api/incidents", json=INCIDENT, headers=bearer(secret))
    assert refused.status_code == 403
    assert "limited by this API token's scopes" in refused.json()["detail"]

    # A token can't get more than its owner's role: an engineer has no user:manage.
    assert sign_in(client, "ana@example.com").status_code == 200
    too_much = client.post(
        "/api/auth/tokens", json={"name": "x", "scopes": ["user:manage"]}, headers=WRITE
    )
    assert too_much.status_code == 422 and "user:manage" in too_much.text
    unknown = client.post(
        "/api/auth/tokens", json={"name": "x", "scopes": ["root:everything"]}, headers=WRITE
    )
    assert unknown.status_code == 422


def test_revoked_expired_and_unknown_tokens_get_401(client, db_session, ana):
    first = new_token(client, "ana@example.com")
    second = new_token(client, "ana@example.com", name="Expiring", expires_in_days=1)

    assert sign_in(client).status_code == 200
    revoked = client.delete(f"/api/auth/tokens/{first['id']}", headers=WRITE)
    assert revoked.status_code == 200 and revoked.json()["active"] is False
    client.cookies.clear()

    row = db_session.get(ApiToken, second["id"])
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()

    for secret in (first["token"], second["token"], "opk_" + "x" * 43, "not-even-a-token"):
        response = client.get("/api/incidents", headers=bearer(secret))
        assert response.status_code == 401, secret
        assert response.headers["WWW-Authenticate"] == "Bearer"


def test_a_deactivated_owners_tokens_stop_working(client, db_session, ana):
    secret = new_token(client, "ana@example.com")["token"]
    ana.is_active = False
    db_session.commit()
    assert client.get("/api/incidents", headers=bearer(secret)).status_code == 401


def test_a_bad_token_is_not_rescued_by_a_cookie(client, ana):
    assert sign_in(client).status_code == 200
    assert client.get("/api/incidents").status_code == 200
    assert client.get("/api/incidents", headers=bearer("opk_wrong")).status_code == 401


def test_tokens_are_managed_from_the_browser_only(client, ana):
    secret = new_token(client, "ana@example.com")["token"]
    for method, path in (("GET", "/api/auth/tokens"), ("POST", "/api/auth/tokens")):
        response = client.request(method, path, json={"name": "x"}, headers=bearer(secret))
        assert response.status_code == 403, (method, path)


def test_listing_and_revoking_only_your_own(client, ana, vic):
    vics = new_token(client, "vic@example.com")
    assert sign_in(client).status_code == 200
    created = client.post("/api/auth/tokens", json={"name": "Laptop"}, headers=WRITE).json()
    listed = client.get("/api/auth/tokens").json()
    assert [token["name"] for token in listed] == ["Laptop"]
    assert "token" not in listed[0] and "token_hash" not in listed[0]
    assert client.delete(f"/api/auth/tokens/{vics['id']}", headers=WRITE).status_code == 404
    assert client.delete(f"/api/auth/tokens/{created['id']}", headers=WRITE).status_code == 200
    # Revoking twice is fine.
    assert client.delete(f"/api/auth/tokens/{created['id']}", headers=WRITE).status_code == 200


def test_token_input_rules(client, ana):
    assert sign_in(client).status_code == 200
    for body in ({"name": ""}, {"name": "x", "expires_in_days": 0}, {"name": "x" * 101}):
        response = client.post("/api/auth/tokens", json=body, headers=WRITE)
        assert response.status_code == 422, body
    never = client.post(
        "/api/auth/tokens", json={"name": "Forever", "expires_in_days": None}, headers=WRITE
    )
    assert never.status_code == 201 and never.json()["expires_at"] is None


# --- our MCP server over HTTP ---------------------------------------------------------------

MCP_HEADERS = {"accept": "application/json, text/event-stream", "host": "127.0.0.1:8001"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


@pytest.fixture
def mcp_http(db_session, monkeypatch):
    monkeypatch.setattr(mcp_server, "open_session", lambda: nullcontext(db_session))
    with TestClient(mcp_server.http_app()) as http:
        yield http


def test_the_mcp_server_needs_a_token(client, mcp_http, ana):
    missing = mcp_http.post("/mcp", json=LIST_TOOLS, headers=MCP_HEADERS)
    assert missing.status_code == 401
    assert missing.headers["WWW-Authenticate"] == "Bearer"
    wrong = mcp_http.post("/mcp", json=LIST_TOOLS, headers={**MCP_HEADERS, **bearer("opk_x")})
    assert wrong.status_code == 401

    secret = new_token(client, "ana@example.com")["token"]
    listed = mcp_http.post("/mcp", json=LIST_TOOLS, headers={**MCP_HEADERS, **bearer(secret)})
    assert listed.status_code == 200, listed.text
    tools = {tool["name"]: tool for tool in listed.json()["result"]["tools"]}
    assert "search_incidents" in tools
    assert "ctx" not in tools["search_incidents"]["inputSchema"]["properties"]


def test_mcp_calls_are_audited_as_the_tokens_owner(client, mcp_http, db_session, vic):
    secret = new_token(client, "vic@example.com")["token"]  # a viewer may read
    call = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "search_incidents", "arguments": {"limit": 1}},
    }
    response = mcp_http.post("/mcp", json=call, headers={**MCP_HEADERS, **bearer(secret)})
    assert response.status_code == 200, response.text
    assert response.json()["result"]["isError"] is False
    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.action == "mcp.tool_called")
        .order_by(AuditEvent.id.desc())
    ).first()
    assert event.actor == "vic@example.com"
