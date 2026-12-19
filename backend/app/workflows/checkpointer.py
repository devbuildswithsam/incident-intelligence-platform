"""Where LangGraph keeps a workflow's state between steps (IIAPP-5, ADR 0025).

A checkpoint is saved after every step of the graph. That is what lets an
investigation stop to ask the engineer, or fail on a rate limit, and continue
later in another process, exactly where it stopped.

- `postgres` (default): the app's own database, through
  `langgraph-checkpoint-postgres`. Its tables (`checkpoints`,
  `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) are created
  and upgraded by the library itself, not by our Alembic migrations
  (alembic/env.py leaves them alone): `prepare_checkpointer()`, called when the
  worker (and, with JOB_EXECUTION=inline, the API) starts. It must run before
  the process opens any transaction: the library builds an index
  CONCURRENTLY, which waits for every open transaction to finish.
- `memory`: this process only. For tests and the evaluation, whose database
  work is rolled back at the end.

The state holds what the steps produced: the redacted evidence pack and the
report, the same data the job row keeps in `result`. Never raw logs.
"""

from functools import lru_cache

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from app.core.config import get_settings

# Tables the checkpointer owns (for alembic/env.py).
CHECKPOINT_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)


@lru_cache(maxsize=1)
def get_checkpointer() -> BaseCheckpointSaver:
    """The configured checkpointer, created once per process."""
    settings = get_settings()
    if settings.investigation_checkpointer == "memory":
        return InMemorySaver()
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    # The same database as the app, as a plain libpq URL (no SQLAlchemy driver).
    url = settings.sqlalchemy_database_url.set(drivername="postgresql")
    pool = ConnectionPool(
        url.render_as_string(hide_password=False),
        min_size=1,
        max_size=4,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=True,
    )
    return PostgresSaver(pool)  # type: ignore[arg-type]


def prepare_checkpointer() -> None:
    """Create or upgrade the Postgres checkpoint tables (safe on every start).
    Call it at process start, before any database transaction (see above)."""
    saver = get_checkpointer()
    setup = getattr(saver, "setup", None)
    if setup is not None and get_settings().investigation_checkpointer == "postgres":
        setup()
