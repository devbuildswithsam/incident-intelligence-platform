"""Database engine and sessions.

- Engine: manages a pool of connections to Postgres. One per app.
- Session: a short-lived "unit of work" used by one request to read/write rows.

Both are created lazily (on first use), so importing this module never
connects to the database. That keeps tests and app startup fast.
"""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.sqlalchemy_database_url,
        # Check a pooled connection is still alive before using it, so a
        # restarted database doesn't cause errors on the next request.
        pool_pre_ping=True,
        connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed afterwards.

    Usage in a route (from P1):
        def list_incidents(db: Annotated[Session, Depends(get_db)]): ...
    """
    with get_sessionmaker()() as session:
        yield session
