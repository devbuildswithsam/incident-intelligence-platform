"""Migrations apply, roll back and re-apply cleanly, and match the models.

These run against the separate test database only; rolling back drops tables.
"""

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text

from alembic import command
from app.workflows.checkpointer import CHECKPOINT_TABLES


def table_names(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def sequence_exists(engine: Engine, name: str) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.execute(
                text("SELECT 1 FROM pg_class WHERE relkind = 'S' AND relname = :name"),
                {"name": name},
            ).scalar()
        )


def trigger_names(engine: Engine, table: str) -> set[str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
                "AND tgrelid = CAST(:table AS regclass)"
            ),
            {"table": table},
        )
        return {row[0] for row in rows}


def test_the_baseline_downgrades_to_empty_and_back(db_engine: Engine, alembic_cfg: Config) -> None:
    """One baseline migration since IIAPP-11 (ADR 0030): down to nothing, up to everything."""
    assert db_engine.url.database.endswith("_test")  # never drop tables elsewhere
    assert "incidents" in table_names(db_engine)

    command.downgrade(alembic_cfg, "base")
    # LangGraph's checkpoint tables belong to the library, not to our migrations.
    assert table_names(db_engine) - CHECKPOINT_TABLES <= {"alembic_version"}
    assert not sequence_exists(db_engine, "incident_ref_seq")

    command.upgrade(alembic_cfg, "head")
    assert "incidents" in table_names(db_engine)
    assert sequence_exists(db_engine, "incident_ref_seq")
    # What the models can't describe, added by hand in the baseline.
    assert trigger_names(db_engine, "audit_events") == {
        "audit_events_no_update_delete",
        "audit_events_no_truncate",
    }


def test_models_match_migrations(db_engine: Engine, alembic_cfg: Config) -> None:
    # `alembic check` compares the models (app/models) with the migrated
    # database and fails if a model was changed without a matching migration.
    command.check(alembic_cfg)


def test_single_head(alembic_cfg: Config) -> None:
    # Two migrations with the same parent (e.g. from two branches) must be
    # merged first; this catches it early.
    assert len(ScriptDirectory.from_config(alembic_cfg).get_heads()) == 1
