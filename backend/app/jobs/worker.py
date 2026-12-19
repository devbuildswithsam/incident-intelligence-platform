"""The worker process: runs queued background jobs, one at a time.

    uv run python -m app.jobs.worker            # keep running (Ctrl+C to stop)
    uv run python -m app.jobs.worker --once     # run what's queued now, then exit

On start it marks jobs left "running" by a stopped or crashed worker as
failed (they can be retried) and logs whether the knowledge index matches the
embedding settings (OPS-43: a warning says how to rebuild it). Then it
repeatedly claims the oldest queued job and runs it. You can start several
workers: SKIP LOCKED makes sure each job is taken by exactly one.

With GRAFANA_POLL_SECONDS set, it also asks Grafana for firing alerts that
often, and they open incidents (OPS-80; off by default).

When WORKER_HEARTBEAT_FILE is set (docker-compose.yml does), the worker touches
that file each time round its loop; `python -m app.jobs.healthcheck` checks
that it is fresh (OPS-58).
"""

import argparse
import logging
import signal
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, suppress
from datetime import timedelta
from pathlib import Path
from types import FrameType

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_sessionmaker
from app.jobs.runner import claim_next_job, fail_stale_jobs, run_job
from app.services.reembed_service import log_index_status
from app.workflows.checkpointer import prepare_checkpointer

logger = logging.getLogger("app.jobs.worker")

# Something that opens a session: `with factory() as session: ...`
SessionFactory = Callable[[], AbstractContextManager[Session]]


class Worker:
    def __init__(
        self, session_factory: SessionFactory | None = None, poll_seconds: float | None = None
    ) -> None:
        settings = get_settings()
        self.session_factory = session_factory or get_sessionmaker()
        self.poll_seconds = poll_seconds if poll_seconds is not None else settings.job_poll_seconds
        self.stale_after = timedelta(seconds=settings.job_stale_seconds)
        self.heartbeat_file: Path | None = settings.worker_heartbeat_file
        self.alert_poll_seconds = settings.grafana_poll_seconds  # OPS-80, 0 = off
        self.next_alert_poll = 0.0  # time.monotonic() of the next poll
        self.stopping = False

    def beat(self) -> None:
        """Touch the heartbeat file (if configured): "this worker is alive"."""
        if self.heartbeat_file is None:
            return
        try:
            self.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
            self.heartbeat_file.touch()
        except OSError as exc:  # never stop running jobs because of the heartbeat
            logger.warning("Could not touch heartbeat file %s: %s", self.heartbeat_file, exc)

    def recover(self) -> int:
        with self.session_factory() as session:
            failed = fail_stale_jobs(session, self.stale_after)
        for job in failed:
            logger.warning("Job %s (%s) was interrupted; marked failed", job.id, job.type)
        return len(failed)

    def run_one(self) -> bool:
        """Run the next queued job. False if there was none."""
        with self.session_factory() as session:
            job = claim_next_job(session)
            if job is None:
                return False
            logger.info("Running job %s (%s), attempt %s", job.id, job.type, job.attempts)
            finished = run_job(session, job)
            logger.info("Job %s %s", finished.id, finished.status)
            return True

    def run_until_empty(self) -> int:
        count = 0
        while not self.stopping and self.run_one():
            count += 1
        return count

    def expire_questions(self) -> int:
        """Default answers for questions nobody answered in time (OPS-64)."""
        from app.services.job_service import JobService  # services import the job system

        try:
            with self.session_factory() as session:
                expired = JobService(session).expire_questions()
        except Exception:  # never stop running jobs because of this check
            logger.exception("Could not check for unanswered questions")
            return 0
        for job in expired:
            logger.info("Job %s: no answer in time, continued with the default", job.id)
        return len(expired)

    def poll_alerts(self) -> int:
        """Every GRAFANA_POLL_SECONDS: Grafana's firing alerts open incidents (OPS-80)."""
        if not self.alert_poll_seconds or time.monotonic() < self.next_alert_poll:
            return 0
        self.next_alert_poll = time.monotonic() + self.alert_poll_seconds
        from app.services.alert_trigger_service import poll_grafana

        try:
            with self.session_factory() as session:
                outcomes = poll_grafana(session)
        except Exception:  # never stop running jobs because of polling
            logger.exception("Could not poll Grafana's alerts")
            return 0
        created = [o.external_ref for o in outcomes if o.outcome == "created"]
        if created:
            logger.info("Grafana alerts opened %s", ", ".join(str(ref) for ref in created))
        return len(created)

    def run_forever(self) -> None:
        while not self.stopping:
            self.beat()
            self.expire_questions()
            self.poll_alerts()
            if not self.run_one():
                time.sleep(self.poll_seconds)

    def stop(self, _signum: int | None = None, _frame: FrameType | None = None) -> None:
        """Finish the current job, then exit (Docker sends SIGTERM on stop)."""
        logger.info("Stopping after the current job")
        self.stopping = True


def main(argv: Sequence[str] | None = None, session_factory: SessionFactory | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.worker", description="Run queued background jobs."
    )
    parser.add_argument("--once", action="store_true", help="run the queued jobs, then exit")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_format, settings.log_level)  # OPS-91

    worker = Worker(session_factory)
    signal.signal(signal.SIGTERM, worker.stop)
    prepare_checkpointer()  # before any transaction (IIAPP-5)
    worker.recover()
    with worker.session_factory() as session:
        log_index_status(session)  # warns when the embedding settings changed (OPS-43)
    if args.once:
        count = worker.run_until_empty()
        logger.info("Ran %s job(s)", count)
        return 0
    logger.info("Worker started; waiting for jobs (every %ss)", worker.poll_seconds)
    with suppress(KeyboardInterrupt):  # Ctrl+C stops the worker quietly
        worker.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
