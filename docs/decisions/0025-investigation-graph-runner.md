# 0025. The investigation as a LangGraph graph inside our job system

- **Status:** Accepted
- **Date:** 2026-12-19
- **Jira:** IIAPP-5 (implements the LangGraph part of [0019](0019-langchain-and-langgraph.md);
  [0014](0014-agent-workflow-orchestration.md) is superseded)

## Context

ADR 0019 (from the brief) chose LangGraph for the investigation workflow, with a
Postgres checkpointer and `interrupt` for "ask the engineer". v1 ran the same 12 steps
on our own job runner (ADR 0014): a fixed list of steps, `should_run` checks to skip
some, and a `Pause` exception to wait for an answer. The UI, the audit trail, the
retry button and the evaluation all read the job and its step rows. ADR 0014's main
worry about LangGraph was "two sources of truth": checkpoint tables plus our rows.

## Decision

- **The graph decides; the job rows show it.** `app/jobs/types/investigation.py`
  builds a `StateGraph` with the 12 v1 steps as nodes. The branches are graph edges:
  - nothing to analyse goes from `check_evidence` straight to `report` (no model call);
  - a weak report goes from `validate` to `refine_retrieve` → `refine_analyse`, at most
    once, because the graph has no cycle.

  The per-step skip rules (questions off, no documents, no tools) stay as checks
  inside their nodes, so each skipped step keeps its reason.
- **The job table stays the queue.** `JobType(..., run=...)` lets a job type run as a
  graph. `app/workflows/graph_runner.py` maps every node to its step row (running →
  succeeded or skipped, with the message), so "How it ran", live progress and retry look
  the same as in v1. The step rows are a view of the run; the checkpoint is the
  workflow's own state. They are written in the same node, one after the other.
- **Human in the loop:** `ask_engineer` calls `interrupt(question)`. The job waits with
  the question (as before); `JobService.answer`, or the timeout's "continue without",
  queues it again, and the runner resumes with `Command(resume=answer)`.
- **Checkpointer:** `langgraph-checkpoint-postgres` in the app's database
  (`INVESTIGATION_CHECKPOINTER=postgres`):
  - Its tables are created by the library at worker or API start, before any
    transaction, because it builds an index `CONCURRENTLY`. Alembic ignores them.
  - A finished run's thread is deleted, since the job rows keep the record.
  - A failed run keeps its thread, so a retry continues at the failed step.
  - Tests and the evaluation use `memory`, because their database work is rolled back.
- **Limits** (brief 7.2):
  - `INVESTIGATION_MAX_STEPS` (25), passed as LangGraph's `recursion_limit`.
  - `INVESTIGATION_TIMEOUT_SECONDS` (900) of running time per run, checked before each
    step. Waiting for an answer doesn't count.
  - `INVESTIGATION_TOKEN_BUDGET` (50,000 tokens in + out, counted from `llm_calls`): no
    model call starts once it's used up, and the second pass is skipped when it wouldn't
    fit, meaning half the budget is already used.
- **Removed (v1):** the runner's `Pause`/`Option` and `should_run` mechanism (only the
  investigation used them) and its skip-only helper checks.

## Alternatives considered

- **Keep v1's runner** (ADR 0014): less code, but the brief asks for LangGraph, and
  IIAPP-7's multi-agent supervisor needs real routing.
- **Graph only, no step rows** (the UI reads the checkpoint): the checkpoint is a blob
  in the library's own format. The UI, the audit trail, the retry button and the
  evaluation would all have to change, and the queue would need replacing.
- **`SqliteSaver` or memory only:** the state would not survive a restart of the
  worker container.

## Consequences

- The same report, citations, second pass and pause-and-ask as v1. The existing
  investigation tests pass unchanged, apart from the ones for the removed generic
  runner mechanism.
- New dependencies: `langgraph`, `langgraph-checkpoint-postgres` (plus `psycopg-pool`).
- IIAPP-7 adds a second graph (supervisor and agents) on the same runner and the same
  checkpointer; the `single` / `multi` setting picks the graph.
- A job created before this change and waiting for an answer has no checkpoint. Once
  answered, it starts the graph from the beginning with its saved results and asks
  again.
