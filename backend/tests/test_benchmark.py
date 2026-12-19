"""The benchmark script and the faster paths it led to (OPS-92)."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.log_entry import LogEntry, LogLevel
from app.repositories.log_entry_repository import LogEntryRepository, escape_like
from app.scripts import benchmark
from tests.test_log_upload import api, create_incident, upload, upload_dir  # noqa: F401

# --- The script's own pieces (no database) ------------------------------------------------


def test_percentiles_are_nearest_rank():
    timing = benchmark.Timing("x", runs=[float(n) for n in range(1, 21)])
    assert timing.percentile(95) == 19.0
    assert timing.percentile(50) == 10.0
    assert timing.percentile(100) == 20.0
    assert "| x | 20 | 10.5 | 19.0 | 20.0 |" in timing.row()


def test_the_synthetic_log_is_repeatable_and_has_what_the_paths_need():
    first = benchmark.log_file(2000, seed=3, service="checkout-api")
    assert first == benchmark.log_file(2000, seed=3, service="checkout-api")
    assert first != benchmark.log_file(2000, seed=4, service="checkout-api")
    text = first.decode()
    assert text.count("\n") == 2000
    assert "Config reloaded: db.pool.max_size changed from 50 to 10" in text
    assert "Deployment started: checkout-api" in text
    assert text.count("Timeout waiting for a connection") > 50  # the spike
    assert "@" not in text  # no email addresses, even fictional ones


def test_the_synthetic_incidents_are_valid_rows():
    import random

    rows = benchmark.incident_rows(200, random.Random(1))
    assert len(rows) == 200
    for row in rows:
        assert row["priority"] in {"P1", "P2", "P3", "P4"}
        assert row["detected_at"] >= row["started_at"]
        assert row["resolved_at"] is None or row["resolved_at"] >= row["started_at"]
        assert "(fictional)" in row["description"]


def test_the_benchmark_refuses_a_database_with_incidents(monkeypatch):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def scalar(self, _query):
            return 3

    engine = SimpleNamespace(url=SimpleNamespace(database="incident_intel"), connect=Connection)
    monkeypatch.setattr(benchmark, "get_engine", lambda: engine)
    monkeypatch.setattr(benchmark.command, "upgrade", lambda *args: None)

    with pytest.raises(SystemExit, match="already has 3 incidents"):
        benchmark.ensure_empty_database(benchmark.BACKEND / "alembic.ini")


@pytest.mark.parametrize("argv", [["--scale", "0"], ["--scale", "3"], ["--runs", "0"]])
def test_bad_arguments_are_refused(argv):
    with pytest.raises(SystemExit) as stopped:
        benchmark.main(argv)
    assert stopped.value.code == 2


# --- The faster paths -------------------------------------------------------------------


def test_like_wildcards_are_escaped():
    assert escape_like("100%_done\\") == "100\\%\\_done\\\\"


@pytest.mark.usefixtures("require_database")
def test_a_large_upload_is_stored_completely_by_copy(api, db_session):  # noqa: F811
    incident_id = create_incident(api)
    content = benchmark.log_file(1000, seed=5, service="order-service")  # < the 200 KB test limit

    assert upload(api, incident_id, "order-service.log", content).status_code == 201

    entries = db_session.scalars(select(LogEntry).order_by(LogEntry.line_no)).all()
    assert len(entries) == 1000
    assert [e.line_no for e in entries[:3]] == [1, 2, 3]
    assert {e.level for e in entries} >= {LogLevel.INFO, LogLevel.ERROR}
    first = entries[0]
    assert first.raw == content.decode().splitlines()[0]
    assert first.timestamp is not None and first.timestamp.tzinfo is not None
    assert isinstance(first.attributes, dict)


@pytest.mark.usefixtures("require_database")
def test_change_candidates_match_any_case_and_only_this_incident(api, db_session):  # noqa: F811
    mine = create_incident(api, "Checkout errors")
    other = create_incident(api, "Something else")
    log = (
        b"2026-11-03 01:00:00,000 INFO  [w-1] c.a.Deploy [trace=1] - DEPLOYMENT STARTED v2\n"
        b"2026-11-03 01:00:01,000 INFO  [w-1] c.a.Cfg [trace=2] - pool size Changed To 10\n"
        b"2026-11-03 01:00:02,000 INFO  [w-1] c.a.Http [trace=3] - request ok\n"
        b"2026-11-03 01:00:03,000 INFO  [w-1] c.a.Http [trace=4] - 100%_done literal\n"
    )
    assert upload(api, mine, "app.log", log).status_code == 201
    assert upload(api, other, "app.log", log.replace(b"v2", b"v3")).status_code == 201

    repo = LogEntryRepository(db_session)
    found = repo.change_candidates(mine, ["deploy", "changed to"], limit=10)

    assert [e.message for e in found] == ["DEPLOYMENT STARTED v2", "pool size Changed To 10"]
    # _ and % in a keyword are plain characters, not LIKE wildcards.
    assert repo.change_candidates(mine, ["st_rted"], limit=10) == []
    assert [e.line_no for e in repo.change_candidates(mine, ["%_d"], limit=10)] == [4]
