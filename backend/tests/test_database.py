"""Tests that talk to a real Postgres (the separate test database).

The `require_database` fixture (tests/conftest.py) skips them locally if no
database is running, and fails them in CI (REQUIRE_DB=1).
"""

import time

from sqlalchemy import create_engine

from app.db.session import get_engine
from app.services.health_service import check_database


def test_check_database_ok_against_real_db(require_database: None) -> None:
    assert check_database(get_engine()) == "ok"


def test_tests_use_the_separate_test_database(require_database: None) -> None:
    # Safety net: if this ever fails, tests could be touching your dev data.
    assert get_engine().url.database.endswith("_test")


def test_check_database_unavailable_does_not_raise_and_is_fast() -> None:
    # Port 1 on localhost: nothing listens there, so connecting fails at once.
    engine = create_engine(
        "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none",
        connect_args={"connect_timeout": 2},
    )
    started = time.monotonic()

    assert check_database(engine) == "unavailable"
    assert time.monotonic() - started < 5
