"""Queue a slow demo job, to watch the job system work.

    uv run python -m app.scripts.demo_job                          # 3 steps of 5 s
    uv run python -m app.scripts.demo_job --seconds 10 --fail-at work

Then, with the worker running (uv run python -m app.jobs.worker), poll
GET /api/jobs/<id> to see each step's progress. With --fail-at, that step
fails on the first attempt; POST /api/jobs/<id>/retry continues from there.
"""

import argparse
import sys
from collections.abc import Sequence

from app.db.session import get_sessionmaker
from app.jobs.types.demo import MAX_SECONDS, STEPS
from app.services.job_service import JobService


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.demo_job", description="Queue a slow demo job."
    )
    parser.add_argument("--seconds", type=float, default=5, help=f"per step, max {MAX_SECONDS}")
    parser.add_argument("--fail-at", choices=STEPS, help="fail this step on the first attempt")
    args = parser.parse_args(argv)

    payload: dict[str, object] = {"seconds": min(max(args.seconds, 0), MAX_SECONDS)}
    if args.fail_at:
        payload["fail_at"] = args.fail_at
    with get_sessionmaker()() as session:
        job = JobService(session).enqueue("demo", payload)
        print(f"Queued demo job {job.id} ({job.status}).")
        print(f"  Progress: GET  http://localhost:8000/api/jobs/{job.id}")
        print(f"  Retry:    POST http://localhost:8000/api/jobs/{job.id}/retry")
    return 0


if __name__ == "__main__":
    sys.exit(main())
