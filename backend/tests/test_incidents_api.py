"""The incident API end to end: HTTP -> route -> service -> repository -> Postgres.

Uses the `client` fixture (tests/conftest.py): a real test database, with
every test's changes rolled back.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

INCIDENTS = "/api/incidents"


def create(client: TestClient, **overrides: Any) -> dict[str, Any]:
    body = {
        "title": "POS transactions failing intermittently",
        "priority": "P1",
        "affected_system": "Retail POS application",
        "category": "application",
        "started_at": "2026-12-01T09:58:00Z",
    }
    body.update(overrides)
    response = client.post(INCIDENTS, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def audit_of(client: TestClient, incident_id: int) -> list[dict[str, Any]]:
    response = client.get(f"{INCIDENTS}/{incident_id}/audit")
    assert response.status_code == 200
    return response.json()


# --- POST /api/incidents -----------------------------------------------------


def test_create_returns_new_incident(client: TestClient) -> None:
    incident = create(client)

    assert incident["id"] > 0
    assert incident["external_ref"].startswith("INC-")
    assert incident["status"] == "New"
    assert incident["environment"] == "production"  # default
    assert incident["resolved_at"] is None
    assert incident["started_at"] == "2026-12-01T09:58:00Z"


def test_create_validation_error_is_422_with_field_details(client: TestClient) -> None:
    response = client.post(INCIDENTS, json={"title": "ab", "priority": "P9"})

    assert response.status_code == 422
    fields = {tuple(error["loc"]) for error in response.json()["detail"]}
    assert ("body", "title") in fields
    assert ("body", "priority") in fields
    assert ("body", "affected_system") in fields  # missing


def test_create_cannot_set_status_or_code(client: TestClient) -> None:
    response = client.post(
        INCIDENTS,
        json={"title": "Valid", "priority": "P2", "affected_system": "POS", "status": "Closed"},
    )

    assert response.status_code == 422


# --- GET /api/incidents/{id} -------------------------------------------------


def test_get_one(client: TestClient) -> None:
    created = create(client)

    response = client.get(f"{INCIDENTS}/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


@pytest.mark.parametrize("method", ["get", "patch"])
def test_unknown_incident_is_404(client: TestClient, method: str) -> None:
    kwargs = {"json": {"title": "New title"}} if method == "patch" else {}

    response = getattr(client, method)(f"{INCIDENTS}/999999", **kwargs)

    assert response.status_code == 404
    assert response.json() == {"detail": "Incident 999999 not found"}


def test_audit_of_unknown_incident_is_404(client: TestClient) -> None:
    assert client.get(f"{INCIDENTS}/999999/audit").status_code == 404


@pytest.mark.parametrize("bad_id", ["abc", "0", "99999999999"])
def test_invalid_id_is_422(client: TestClient, bad_id: str) -> None:
    assert client.get(f"{INCIDENTS}/{bad_id}").status_code == 422


# --- PATCH /api/incidents/{id} -----------------------------------------------


def test_patch_changes_only_sent_fields(client: TestClient) -> None:
    created = create(client)

    response = client.patch(f"{INCIDENTS}/{created['id']}", json={"priority": "P2"})

    assert response.status_code == 200
    updated = response.json()
    assert updated["priority"] == "P2"
    assert updated["title"] == created["title"]
    assert updated["external_ref"] == created["external_ref"]


def test_patch_resolve_fills_resolved_at_and_reopen_clears_it(client: TestClient) -> None:
    incident_id = create(client)["id"]

    resolved = client.patch(f"{INCIDENTS}/{incident_id}", json={"status": "Resolved"}).json()
    assert resolved["status"] == "Resolved"
    assert resolved["resolved_at"] is not None

    reopened = client.patch(f"{INCIDENTS}/{incident_id}", json={"status": "In Progress"}).json()
    assert reopened["status"] == "In Progress"
    assert reopened["resolved_at"] is None


def test_patch_time_checked_against_stored_values(client: TestClient) -> None:
    # started_at 09:58 is stored; resolving at 09:00 is impossible.
    incident_id = create(client)["id"]

    response = client.patch(
        f"{INCIDENTS}/{incident_id}", json={"resolved_at": "2026-12-01T09:00:00Z"}
    )

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", "resolved_at"]
    assert error["msg"] == "resolved_at cannot be before started_at"
    assert error["type"] == "rule_violation"


@pytest.mark.parametrize(
    "body",
    [{"status": "Done"}, {"title": None}, {"external_ref": "INC-1"}, {"title": "  "}],
)
def test_patch_validation_errors(client: TestClient, body: dict[str, Any]) -> None:
    incident_id = create(client)["id"]

    assert client.patch(f"{INCIDENTS}/{incident_id}", json=body).status_code == 422


# --- Audit trail ---------------------------------------------------------------


def test_audit_trail_records_create_update_and_status_change(client: TestClient) -> None:
    incident_id = create(client)["id"]
    client.patch(f"{INCIDENTS}/{incident_id}", json={"title": "POS card payments failing"})
    client.patch(f"{INCIDENTS}/{incident_id}", json={"status": "Resolved"})

    created, updated, status_changed = audit_of(client, incident_id)

    assert created["action"] == "incident.created"
    assert created["actor"] == "local-engineer"
    assert created["after"]["status"] == "New"

    assert updated["action"] == "incident.updated"
    assert updated["before"] == {"title": "POS transactions failing intermittently"}
    assert updated["after"] == {"title": "POS card payments failing"}

    assert status_changed["action"] == "incident.status_changed"
    assert status_changed["before"] == {"status": "New", "resolved_at": None}
    assert status_changed["after"]["status"] == "Resolved"
    assert status_changed["after"]["resolved_at"] is not None


def test_patch_without_real_changes_adds_no_audit_event(client: TestClient) -> None:
    created = create(client)

    client.patch(f"{INCIDENTS}/{created['id']}", json={"priority": created["priority"]})

    assert [event["action"] for event in audit_of(client, created["id"])] == ["incident.created"]


def test_rejected_patch_adds_no_audit_event(client: TestClient) -> None:
    incident_id = create(client)["id"]

    client.patch(f"{INCIDENTS}/{incident_id}", json={"resolved_at": "2026-12-01T09:00:00Z"})

    assert len(audit_of(client, incident_id)) == 1


# --- GET /api/incidents (list) -----------------------------------------------


@pytest.fixture
def three_incidents(client: TestClient) -> list[dict[str, Any]]:
    return [
        create(client, title="Payment gateway timeouts", priority="P1", environment="production"),
        create(
            client,
            title="Inventory sync delayed",
            priority="P3",
            category="database",
            description="Nightly job is 50% slower",
        ),
        create(client, title="Login page slow", priority="P2", environment="staging"),
    ]


def list_titles(client: TestClient, query: str = "") -> list[str]:
    response = client.get(f"{INCIDENTS}{query}")
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]


def test_list_newest_first_by_default(client: TestClient, three_incidents: list) -> None:
    assert list_titles(client) == [
        "Login page slow",
        "Inventory sync delayed",
        "Payment gateway timeouts",
    ]


def test_list_search_in_title_description_and_code(
    client: TestClient, three_incidents: list
) -> None:
    assert list_titles(client, "?q=TIMEOUT") == ["Payment gateway timeouts"]  # any case
    assert list_titles(client, "?q=nightly") == ["Inventory sync delayed"]  # description
    code = three_incidents[2]["external_ref"]
    assert list_titles(client, f"?q={code}") == ["Login page slow"]


def test_list_search_treats_percent_literally(client: TestClient, three_incidents: list) -> None:
    # "%" is a LIKE wildcard; it must only match a real "%".
    assert list_titles(client, "?q=50%25") == ["Inventory sync delayed"]  # %25 = "%"
    assert list_titles(client, "?q=%25%25") == []


def test_list_filters_combine(client: TestClient, three_incidents: list) -> None:
    assert list_titles(client, "?environment=staging") == ["Login page slow"]
    assert list_titles(client, "?priority=P1&priority=P3&sort=priority") == [
        "Payment gateway timeouts",
        "Inventory sync delayed",
    ]
    assert list_titles(client, "?priority=P1&category=database") == []


def test_list_pagination(client: TestClient, three_incidents: list) -> None:
    response = client.get(f"{INCIDENTS}?page=2&page_size=2&sort=title")

    body = response.json()
    assert body["total"] == 3
    assert body["page"] == 2
    assert body["page_size"] == 2
    assert [item["title"] for item in body["items"]] == ["Payment gateway timeouts"]


@pytest.mark.parametrize(
    "query",
    ["?sort=hacked", "?sort=id;DROP TABLE incidents", "?page=0", "?page_size=101", "?stauts=New"],
)
def test_list_rejects_bad_parameters(client: TestClient, query: str) -> None:
    assert client.get(f"{INCIDENTS}{query}").status_code == 422


def test_list_empty(client: TestClient) -> None:
    assert client.get(INCIDENTS).json() == {"items": [], "total": 0, "page": 1, "page_size": 20}
