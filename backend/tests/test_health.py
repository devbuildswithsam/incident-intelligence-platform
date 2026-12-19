"""GET /api/health: the API and its database, ok or degraded."""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app
from app.services.health_service import get_database_status


@pytest.fixture
def app() -> FastAPI:
    return create_app()


def _client_with_database(app: FastAPI, status: str) -> TestClient:
    """A test client where the database check always returns `status`.

    dependency_overrides swaps a FastAPI dependency for a fake one, so these
    tests don't need a real database.
    """
    app.dependency_overrides[get_database_status] = lambda: status
    return TestClient(app)


@pytest.fixture
def client_db_up(app: FastAPI) -> Iterator[TestClient]:
    with _client_with_database(app, "ok") as client:
        yield client


@pytest.fixture
def client_db_down(app: FastAPI) -> Iterator[TestClient]:
    with _client_with_database(app, "unavailable") as client:
        yield client


def test_health_ok_when_database_up(client_db_up: TestClient) -> None:
    response = client_db_up.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__, "database": "ok"}


def test_health_degraded_when_database_down(client_db_down: TestClient) -> None:
    response = client_db_down.get("/api/health")

    # Still 200: the API itself is up and answering.
    assert response.status_code == 200
    assert response.json() == {
        "status": "degraded",
        "version": __version__,
        "database": "unavailable",
    }


def test_unknown_route_returns_404(client_db_up: TestClient) -> None:
    response = client_db_up.get("/api/does-not-exist")

    assert response.status_code == 404
