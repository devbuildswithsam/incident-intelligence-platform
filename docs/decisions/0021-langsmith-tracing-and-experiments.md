# 0021. LangSmith for tracing, datasets, experiments and feedback

- **Status:** Accepted (decided in `PROJECT_BRIEF.md` section 6; recorded under IIAPP-1).
- **Date:** 2026-12-19
- **Jira:** IIAPP-1 (settings), IIAPP-2 (tracing), IIAPP-9 (datasets, experiments, feedback).
  Replaced the Langfuse tracing of [0018](0018-observability.md) in IIAPP-2;
  request IDs, logs and `/api/metrics` from 0018 stay.

## Context

With LangChain and LangGraph (ADR 0019), one investigation becomes many model calls
and graph steps, and multi-agent runs make it more. We need to see what each agent did,
compare prompt versions and runs against a dataset, and attach engineers' feedback
to the run that produced a report. v1 had optional Langfuse tracing through its HTTP
API, written for its own provider interface.

## Decision

- **LangSmith** (the `langsmith` SDK, which LangChain uses for tracing) on the free
  **Developer plan**: 1 seat, about 5k traces a month, no card (it stops at the limit
  rather than charging).
- **Off by default.** Tracing is switched on by settings (`LANGSMITH_TRACING`), with
  **sampling** (`LANGSMITH_TRACING_SAMPLING_RATE`, 0–1) because multi-agent runs create
  many traces. `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT` (EU
  workspaces use `https://eu.api.smith.langchain.com`).
- Traces are tagged with the request ID, prompt version and user **role**. Never user
  secrets, never unredacted text: only redacted prompts reach the models, so only
  redacted text can reach a trace. A failing LangSmith never stops an investigation.
- **As built in IIAPP-2** (`backend/app/ai/llm/tracing.py`, `LlmService`): every call
  runs inside `langsmith.tracing_context(enabled=..., client=..., project_name=...,
  tags=..., metadata=...)`, so our settings are the only switch (a stray
  `LANGSMITH_TRACING` environment variable does nothing). Sampling is keyed on the
  investigation, so an investigation is traced whole or not at all. The client's
  `hide_inputs` / `hide_outputs` hooks run the redactor over every trace once more
  before it leaves the process, the same second line of defence v1's Langfuse tracer
  had. Tags: `purpose:…`, `prompt:…`, `role:…`; metadata: request ID, prompt version,
  user role, investigation and job IDs.
- IIAPP-9: the golden dataset is synced to a LangSmith dataset; evaluation runs are
  LangSmith experiments; per-report feedback is also sent as feedback on the trace
  (`create_feedback`).
- Everything still works with LangSmith off and no key: local evaluation results are
  written to the repo as before.

## Alternatives considered

- **Keep Langfuse** (self-hostable, open source). A good fit for v1, but self-hosting
  it today needs several containers (Postgres, ClickHouse, Redis, S3-compatible store),
  too much for this laptop, and LangSmith's datasets/experiments integrate directly
  with LangChain and LangGraph.
- **OpenTelemetry.** Deferred in the brief (section 6).
- **No tracing, only our `llm_calls` table.** Free and simple, but it can't show a
  multi-agent trajectory or run experiments.

## Consequences

- A hosted service (free tier) receives redacted traces when switched on: data must
  stay fictional/synthetic, which it is.
- Sampling and the off default protect the monthly trace limit.
