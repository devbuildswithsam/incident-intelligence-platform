# 0018. Observability: request IDs, structured logs, a Prometheus page, optional Langfuse over HTTP

- **Status:** Accepted. Chosen by Claude under the owner's P8 go-ahead on 2026-12-06; the owner reviews it.
  The Langfuse tracing part (point 4) is **Superseded by [0021](0021-langsmith-tracing-and-experiments.md)**
  (IIAPP-2: LangSmith). Request IDs, structured logs and `/api/metrics` stay.
- **Date:** 2026-12-07
- **Jira:** OPS-91 (epic OPS-50, P8).

## Context

When something goes wrong in a running Incident Intelligence, an operator needs to answer
three questions quickly:

1. *What happened to this one request?* (a user reports an error)
2. *Is the system healthy?* (request rate, errors, slow routes, queue length,
   LLM calls and cost)
3. *What did the model see and answer during this investigation?*

Until v0.4.0 there was no request ID, log lines were plain text without
context, and LLM calls were only in the `llm_calls` table. The spec (module
13) asks for logs, metrics and optional LLM tracing, while keeping the app
self-hosted, free and small.

## Decision

1. **Request IDs.** A plain ASGI middleware (`app/api/middleware.py`) takes
   a safe `X-Request-ID` from the caller (letters, digits, `.`, `_`, `-`, up to
   64 characters) or makes one, puts it in a context variable, returns it in
   the response header and writes one access-log line per request. A crash
   answers a JSON 500 that contains the ID. Jobs store the ID of the request
   that queued them (`jobs.request_id`, migration 0031), and the worker runs
   the job under it, so one ID links the API's and the worker's lines.
2. **Logs with the standard `logging` module.** `LOG_FORMAT=text` (default)
   or `json` (one object per line, for Loki, Elasticsearch and similar);
   every line carries the request ID. `LOG_LEVEL` sets the level.
3. **`GET /api/metrics` in the Prometheus text format, written by hand.**
   Requests (count and a latency histogram, labelled by route *template*)
   come from memory. Jobs, LLM calls, tokens, cost and tool calls are counted
   in the database, which already records them, so the numbers include the
   worker's work and survive restarts. Access: open when sign-in is off,
   otherwise an admin or a scraper with `METRICS_TOKEN`.
4. **Langfuse tracing, optional and off by default**, through Langfuse's
   public HTTP ingestion API (`POST /api/public/ingestion`) with the standard
   library's `urllib`, like our LLM providers. Each investigation is one
   trace (a fixed trace ID per investigation); each LLM call is a generation
   in it. Prompts and answers are run through the redactor again before they
   are sent. A failing Langfuse logs a warning and never stops the
   investigation; a short timeout (`LANGFUSE_TIMEOUT_SECONDS`) limits the
   wait.

## Alternatives considered

- **`prometheus-client` library.** It's the standard and well made, but we
  need a handful of counters and one histogram, and it has its own process
  model (multi-process mode for several workers). About 100 lines of our own
  code cover what we need and are easy to read. If the metrics grow a lot,
  switching is simple: the metric names stay the same.
- **OpenTelemetry (traces, metrics, logs).** The most complete answer, but
  it brings several packages, a collector to run and a lot of new concepts.
  It is the right next step for a team with an OTel backend; request IDs
  and JSON logs are a good base for it.
- **The Langfuse Python SDK.** It batches in a background thread and adds
  dependencies. Our calls are few (a handful per investigation), so one small
  synchronous POST per call is enough, and it is easy to test with a fake
  sender. Its threads would also make "a failure never breaks anything"
  harder to prove.
- **Structured logging libraries (structlog, loguru).** Nice, but the
  standard library's formatter and filter do the job in ~50 lines.

## Consequences

- No new dependency, no new container. Prometheus, Grafana and Langfuse are
  the operator's choice and are not part of `docker compose up`.
- Request metrics are per process: with several API processes, Prometheus
  scrapes each one (or adds them up). The database-backed numbers are the
  same from every process.
- Route templates keep the number of label values small. Unknown paths are
  counted as `unmatched`, not by their raw path.
- A Langfuse call adds up to `LANGFUSE_TIMEOUT_SECONDS` to an LLM call when
  Langfuse is slow. Investigations run in the worker, so users don't wait on
  it. If this becomes a problem, sending can move to a background queue.
- Langfuse only ever receives redacted text, but it is still a copy of
  prompts and answers in another system. It's off by default, and the docs
  say so.
- Alembic's `fileConfig` no longer switches off loggers that already exist
  (`disable_existing_loggers=False`), so log lines aren't lost when
  migrations run inside a process (as in the tests).
