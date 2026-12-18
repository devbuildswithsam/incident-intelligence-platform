"""Alembic migration environment.

Alembic runs this file for every command (upgrade, downgrade, revision ...).
The database URL comes from our app settings (DATABASE_URL / POSTGRES_*),
never from alembic.ini, so no credentials live in a committed file.
"""

from logging.config import fileConfig

from sqlalchemy import create_engine, pool

import app.models  # noqa: F401  (registers every table on Base.metadata)
from alembic import context
from app.core.config import get_settings
from app.db.base import Base

config = context.config

# Use the logging setup from alembic.ini, without switching off the app's
# loggers that already exist (when migrations run inside a process, e.g. the
# tests, those would otherwise go silent; OPS-91).
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# The tables Alembic compares against when autogenerating migrations
# (`import app.models` above makes sure they are all registered).
target_metadata = Base.metadata

database_url = get_settings().sqlalchemy_database_url

# Created at run time, one per embedding configuration (ADR 0011), so they are
# not in the models: autogenerate must not try to drop them.
RUNTIME_INDEX_PREFIX = "ix_knowledge_chunks_hnsw_cfg_"


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    return not (type_ == "index" and name and name.startswith(RUNTIME_INDEX_PREFIX))


def run_migrations_offline() -> None:
    """Generate SQL without connecting (alembic upgrade head --sql)."""
    context.configure(
        url=database_url.render_as_string(hide_password=False),
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connect to the database and apply migrations."""
    connectable = create_engine(database_url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
