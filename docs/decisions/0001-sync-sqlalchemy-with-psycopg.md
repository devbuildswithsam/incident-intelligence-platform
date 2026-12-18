# 0001. Synchronous SQLAlchemy with the psycopg 3 driver

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-5

## Context

The backend needs to talk to PostgreSQL. SQLAlchemy 2.x supports two styles:

- **sync:** normal functions, `session.execute(...)`
- **async:** `async def`, `await session.execute(...)`, with an async driver

We also have to pick a driver: the library that actually speaks the Postgres
protocol.

The project owner is learning full-stack engineering, and the expected load is
small (a self-hosted tool for a support team). Long-running AI work runs in a
separate worker process (P3), not inside web requests.

## Decision

Use **synchronous SQLAlchemy 2.x** with the **psycopg 3** driver
(`psycopg[binary]`, URL scheme `postgresql+psycopg://`). Routes that use the
database are plain `def` functions. FastAPI runs them in a thread pool, so
they don't block other requests.

## Alternatives considered

- **Async SQLAlchemy + asyncpg:** a little more throughput under heavy
  concurrency. But every database function becomes `async`/`await`, and there
  are more pitfalls (lazy loading raises errors, mixing sync and async code,
  harder tests). That isn't worth it at our scale.
- **psycopg2:** the older, very common driver, now in maintenance mode.
  psycopg 3 is its modern successor and also supports async if we ever need it.

## Consequences

- Simpler code and tests, and errors are easier to understand.
- Thread pool limits apply. Fine for our load, and easy to tune.
- If we ever need async, psycopg 3 supports it, so we can switch the engine
  without changing drivers.
