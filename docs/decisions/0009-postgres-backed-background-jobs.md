# 0009. Background jobs in Postgres, not Redis/Celery

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-27

## Context

Some work is too slow for a web request:

- parsing a large log file
- an AI investigation: several steps, and an LLM call that can take a minute and be retried after a rate limit

The spec asks that starting such work returns at once, that the UI shows each
step's progress, that progress survives a page refresh, and that a failed
step can be retried without starting over (Module 3, "Background
investigation jobs").

That needs a job queue plus a worker process. The usual Python answer is
Celery with Redis or RabbitMQ.

## Decision

Store jobs in **PostgreSQL**, the database we already run, and add a small
worker process (`python -m app.jobs.worker`).

- **Tables:**
  - `jobs`: type, status (queued → running → succeeded / failed), payload, result, error, attempts, timestamps, heartbeat
  - `job_steps`: one row per step, in order, each with its own status, times and message
- **Claiming:** the worker takes the oldest queued job with `SELECT … FOR UPDATE SKIP LOCKED`. A job another worker is claiming is skipped, not waited for, so several workers can run side by side and never take the same job.
- **Progress:** every step change is committed at once, so the API sees it while the job runs. `GET /api/jobs/{id}` returns the job and its steps for polling.
- **Retries:** a failed job can be queued again (`POST /api/jobs/{id}/retry`). Steps that already succeeded are skipped, and their results are kept in the job's `result`. The job continues at the failed step.
- **Interrupted jobs:** a job still "running" with no heartbeat for `JOB_STALE_SECONDS` (default 10 minutes) when a worker starts was interrupted by a crash or restart. It's marked failed, so it can be retried.
- **Job types:** each is a name plus an ordered list of plain Python step functions (`app/jobs/types/`). First types: `parse_log_file` (log parsing moved out of the upload request) and `demo` (for trying the system).
- **`JOB_EXECUTION=inline`:** runs a job at once inside the request. It's for tests (no worker process needed) and quick experiments only. The default, and the Docker setup, is `worker`.
- **Docker Compose:** a `worker` service uses the backend image with a different command.

## Alternatives considered

- **Celery + Redis (or RabbitMQ):** the standard choice and very capable, but it would add:
  - two new moving parts: a broker container and Celery's configuration
  - job state split between the broker and our database
  - a lot to learn

  Our volume is tiny: a few jobs per incident. Postgres handles it easily, and the job state lives next to the data it belongs to, in the same transactions.
- **FastAPI `BackgroundTasks`:** runs in the API process after the response. Simple, but jobs are lost on restart, there's no retry and no way to run them elsewhere.
- **RQ / Dramatiq / arq:** smaller than Celery, but still need Redis.

The technology adoption rule (spec Section 9) says Redis or a queue is added
"only if the database-backed job table proves insufficient". If volume ever
grows, the step functions can move to another runner unchanged.

## Consequences

- One more process to run in development: `uv run python -m app.jobs.worker` (Docker Compose starts it).
- Uploads now answer before parsing finishes. The file shows "uploaded" until the worker has parsed it, and the UI polls until then.
- Polling the database every second (`JOB_POLL_SECONDS`) while idle is a negligible load. `LISTEN/NOTIFY` could make pickup instant later if needed.
- Step functions should be safe to run again: an interrupted step is retried from its start.
