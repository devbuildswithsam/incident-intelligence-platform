"""Shared test setup: every test uses a separate database, never the dev one.

The test database has the same name as the configured one plus "_test"
(incident_intel -> incident_intel_test), on the same Postgres server. Pointing
DATABASE_URL at it here, before any test runs, means everything (the app,
get_engine(), Alembic) uses it automatically.

Database tests are skipped locally if Postgres isn't running
(`docker compose up -d db`). In CI, REQUIRE_DB=1 turns that skip into a failure.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings, get_settings
from app.db.session import get_db, get_engine, get_sessionmaker
from app.guardrails.rate_limit import ai_limiter
from app.main import create_app
from app.repositories.vector_repository import reset_client_cache

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _test_database_url() -> URL:
    configured = Settings().sqlalchemy_database_url
    name = configured.database or "incident_intel"
    if not name.endswith("_test"):
        name = f"{name}_test"
    return configured.set(database=name)


TEST_DATABASE_URL = _test_database_url()
os.environ["DATABASE_URL"] = TEST_DATABASE_URL.render_as_string(hide_password=False)
# Background jobs (log parsing, investigations) run at once, inside the
# request, so tests see their results without a worker process. Tests of the
# worker itself switch this back to "worker".
os.environ["JOB_EXECUTION"] = "inline"
# Investigation checkpoints in this process (IIAPP-5): the database work of a
# test is rolled back, so Postgres checkpoints would outlive it.
# test_investigation_graph.py checks the Postgres one itself.
os.environ["INVESTIGATION_CHECKPOINTER"] = "memory"
# Don't queue an embed_incident job (OPS-41) after every incident change: most
# tests aren't about similar incidents, and the extra jobs and embedding calls
# would get in their way. test_similar_incidents.py turns it back on.
os.environ["SIMILAR_INCIDENTS_AUTO_EMBED"] = "false"
# Sign-in is on by default (OPS-87), but most tests are about other things and
# call the API without signing in. test_auth.py and test_roles.py switch it on
# with their `auth_on` fixture. (An environment variable beats a local .env.)
os.environ["AUTH_ENABLED"] = "false"
# Vectors go to a Qdrant inside the test process (IIAPP-3): no server needed.
# `fresh_qdrant` below gives every test an empty one, as the rolled-back
# database gives it an unchanged Postgres.
os.environ["QDRANT_URL"] = ":memory:"
# Forget anything created with the old settings.
get_settings.cache_clear()
get_engine.cache_clear()
get_sessionmaker.cache_clear()


def alembic_config() -> Config:
    """Alembic settings for running migrations from tests."""
    return Config(str(BACKEND_DIR / "alembic.ini"))


def _create_test_database_if_missing() -> None:
    # CREATE DATABASE can't run inside a transaction, hence AUTOCOMMIT. We
    # connect to the built-in "postgres" database to create ours.
    server = create_engine(
        TEST_DATABASE_URL.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        connect_args={"connect_timeout": 2},
    )
    try:
        with server.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": TEST_DATABASE_URL.database},
            ).scalar()
            if not exists:
                # The name can't be a bind parameter; it comes from our own
                # settings (not user input) and is quoted as an identifier.
                quoted = connection.dialect.identifier_preparer.quote(TEST_DATABASE_URL.database)
                connection.execute(text(f"CREATE DATABASE {quoted}"))
    finally:
        server.dispose()


@pytest.fixture(scope="session")
def require_database() -> Iterator[None]:
    """Make sure the test database exists and is migrated to the latest schema."""
    try:
        _create_test_database_if_missing()
    except OperationalError:
        if os.environ.get("REQUIRE_DB") == "1":
            pytest.fail("REQUIRE_DB=1 but the database is not reachable")
        pytest.skip("No database running (start one with: docker compose up -d db)")

    command.upgrade(alembic_config(), "head")
    yield
    get_engine().dispose()


@pytest.fixture(autouse=True)
def fresh_rate_limit() -> Iterator[None]:
    """Each test starts with no AI requests counted (app/guardrails/rate_limit.py)."""
    ai_limiter.clear()
    yield
    ai_limiter.clear()


@pytest.fixture(autouse=True)
def fresh_qdrant() -> Iterator[None]:
    reset_client_cache()
    yield
    reset_client_cache()


@pytest.fixture
def alembic_cfg() -> Config:
    return alembic_config()


@pytest.fixture
def db_engine(require_database: None) -> Engine:
    return get_engine()


@pytest.fixture
def db_session(db_engine: Engine) -> Iterator[Session]:
    """A session whose changes are all undone after the test.

    The whole test runs inside one outer transaction that is rolled back at
    the end. The session's own commits only release savepoints inside it, so
    even code that calls commit() leaves no trace.
    """
    with db_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def client(db_session: Session) -> Iterator[TestClient]:
    """An API client whose requests use the test's rolled-back session.

    dependency_overrides swaps get_db (the real per-request session) for
    db_session, so API calls in a test see each other's changes, and
    everything is undone afterwards.
    """
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as test_client:
        yield test_client
