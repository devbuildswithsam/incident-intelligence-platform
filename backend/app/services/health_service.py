"""Health checks for the app's dependencies (business logic, no HTTP code)."""

import logging
from typing import Literal

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import get_engine

logger = logging.getLogger(__name__)

DatabaseStatus = Literal["ok", "unavailable"]


def check_database(engine: Engine) -> DatabaseStatus:
    """Run `SELECT 1` against the database. Never raises an error.

    A health check must not crash when the thing it checks is down. It
    reports "unavailable" instead, so the API can still answer.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        # Log the error type only: messages can contain connection details.
        logger.warning("Database health check failed: %s", type(exc).__name__)
        return "unavailable"
    return "ok"


def get_database_status() -> DatabaseStatus:
    """FastAPI dependency: check the app's real database.

    Tests replace it with `app.dependency_overrides` to simulate up/down.
    """
    return check_database(get_engine())
