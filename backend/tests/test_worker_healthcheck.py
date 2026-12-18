"""Tests for the worker heartbeat and its Docker healthcheck (OPS-58)."""

import time
from contextlib import nullcontext

from app.core.config import get_settings
from app.jobs import healthcheck
from app.jobs import worker as worker_module


def test_a_fresh_heartbeat_is_healthy(tmp_path):
    beat = tmp_path / "heartbeat"
    beat.touch()
    assert healthcheck.check_heartbeat(beat, max_age_seconds=60) is None


def test_an_old_heartbeat_is_unhealthy(tmp_path):
    beat = tmp_path / "heartbeat"
    beat.touch()
    problem = healthcheck.check_heartbeat(beat, max_age_seconds=60, now=time.time() + 120)
    assert problem is not None
    assert "old" in problem


def test_a_missing_heartbeat_is_unhealthy(tmp_path):
    problem = healthcheck.check_heartbeat(tmp_path / "nothing", max_age_seconds=60)
    assert problem is not None
    assert "does not exist" in problem


def test_no_heartbeat_file_configured_is_unhealthy():
    assert healthcheck.check_heartbeat(None, max_age_seconds=60) is not None


def test_the_command_exit_code_follows_the_heartbeat(tmp_path, monkeypatch, capsys):
    beat = tmp_path / "heartbeat"
    monkeypatch.setattr(get_settings(), "worker_heartbeat_file", beat)
    assert healthcheck.main() == 1
    assert "unhealthy" in capsys.readouterr().out
    beat.touch()
    assert healthcheck.main() == 0
    assert capsys.readouterr().out.strip() == "healthy"


def _worker(monkeypatch, beat):
    monkeypatch.setattr(get_settings(), "worker_heartbeat_file", beat)
    return worker_module.Worker(session_factory=lambda: nullcontext(None), poll_seconds=0.01)


def test_the_worker_loop_touches_the_heartbeat(tmp_path, monkeypatch):
    beat = tmp_path / "sub" / "heartbeat"  # the folder is created too
    worker = _worker(monkeypatch, beat)

    def run_one():
        worker.stopping = True  # one round of the loop, then stop
        return False

    monkeypatch.setattr(worker, "run_one", run_one)
    monkeypatch.setattr(worker, "expire_questions", lambda: 0)  # no database here (OPS-64)
    worker.run_forever()
    assert beat.exists()
    assert healthcheck.check_heartbeat(beat, max_age_seconds=60) is None


def test_no_heartbeat_file_means_nothing_is_written(tmp_path, monkeypatch):
    worker = _worker(monkeypatch, None)
    worker.beat()  # must not fail
    assert list(tmp_path.iterdir()) == []


def test_a_heartbeat_that_cannot_be_written_does_not_stop_the_worker(tmp_path, monkeypatch):
    # Record the warning directly: other tests (Alembic's logging setup) may
    # disable this logger, which would hide it from caplog.
    warnings: list[str] = []
    monkeypatch.setattr(worker_module.logger, "warning", lambda msg, *args: warnings.append(msg))
    blocker = tmp_path / "a-file"
    blocker.write_text("x")
    worker = _worker(monkeypatch, blocker / "heartbeat")  # parent is a file: can't create
    worker.beat()  # must not raise
    assert warnings == ["Could not touch heartbeat file %s: %s"]
