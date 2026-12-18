"""Is the worker alive? A cheap check for Docker's healthcheck (OPS-58).

    python -m app.jobs.healthcheck      # exit 0 = healthy, 1 = unhealthy

The worker touches WORKER_HEARTBEAT_FILE each time round its loop (see
app/jobs/worker.py). This command only looks at that file's age: no database
connection, no network, so it is fast and can run every few seconds. Healthy
means the file exists and is younger than WORKER_HEARTBEAT_MAX_AGE_SECONDS.
"""

import sys
import time
from pathlib import Path

from app.core.config import get_settings


def check_heartbeat(
    path: Path | None, max_age_seconds: float, now: float | None = None
) -> str | None:
    """Return None if the heartbeat is fresh, otherwise the reason it isn't."""
    if path is None:
        return "WORKER_HEARTBEAT_FILE is not set, so there is no heartbeat to check"
    try:
        modified = path.stat().st_mtime
    except FileNotFoundError:
        return f"no heartbeat yet ({path} does not exist)"
    age = (time.time() if now is None else now) - modified
    if age > max_age_seconds:
        return f"heartbeat is {age:.0f}s old (limit {max_age_seconds:.0f}s)"
    return None


def main() -> int:
    """No options: the file and the age limit come from the settings."""
    settings = get_settings()
    problem = check_heartbeat(
        settings.worker_heartbeat_file, settings.worker_heartbeat_max_age_seconds
    )
    if problem:
        print(f"unhealthy: {problem}")
        return 1
    print("healthy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
