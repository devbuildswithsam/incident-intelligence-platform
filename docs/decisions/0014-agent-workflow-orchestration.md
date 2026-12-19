# 0014. Agent workflows: extend our job runner or adopt LangGraph

- **Status:** **Superseded by [0019](0019-langchain-and-langgraph.md)** (LangGraph adopted; implemented in IIAPP-5, [0025](0025-investigation-graph-runner.md)). Was: accepted (option A, chosen by the owner on 2026-12-05)
- **Date:** 2026-12-05
- **Story:** OPS-61 (epic OPS-47, P5; builds on ADR 0008 and ADR 0009)

## Context

P5 asks the investigation to stop being a fixed line of steps (spec Module 6,
P5 epic). It needs three new abilities:

1. **Branch on the evidence:** run different steps when there are no logs,
   no documents, or very little evidence (OPS-62).
2. **Loop, but bounded:** when the citation check finds a weak report, fetch
   more evidence and analyse once more (OPS-63).
3. **Pause for the engineer and resume:** stop with a question ("No logs:
   upload them or continue without?"), wait, possibly across a restart, and
   carry on with the answer (OPS-64).

The spec names LangGraph for exactly this ("when the investigation needs
branching, loops, retries, or pausing for human approval"). Its technology
adoption rule (Section 9) also says a framework is added only when it solves
a problem the simpler option can't, and a decision note must say what that
simpler option was.

**What we already have (M1).** The seven-step investigation runs as a job in
our Postgres job table (ADR 0009). The worker:

- claims jobs;
- runs the steps in order and saves each step's output (`context.state`) as
  it finishes;
- retries a failed job from the failed step, not from the start;
- marks interrupted jobs as failed, so a retry continues;
- records every step's status and message, which the UI shows live in
  "How it ran".

Steps can already be skipped with a reason (the knowledge steps under
`rca_v1`). Durable state and resume-after-failure, the hard parts of a
workflow engine, are already built and tested.

**What M1's evaluation tells us.** Baseline run `20261205-093621` (fresh database, offline
mock LLM, 16 scenarios; see [evaluation.md](../evaluation.md#p5-baseline-m1-2026-12-05)):

- citation validity 100%;
- key evidence in the pack 95%;
- no hypothesis labelled confirmed 100%;
- **insufficient-evidence handling 0%**: scenarios 15 (ambiguous slow
  checkout) and 16 (missing upstream logs) both fail.

These are the cases where an adaptive workflow, one that asks the engineer
for the missing logs or says plainly that evidence is thin, should help. P5
must move that number up and keep the others where they are.

## The prototype

To compare the options on evidence rather than opinion, the hardest part was
written both ways. The prototype was a scratch script, not committed: the
LangGraph version was run with `uv run --with langgraph`, so the project's
dependencies didn't change. The miniature flow:

```text
collect → (no logs?) ASK THE ENGINEER [pause] → retrieve → analyse → validate
                                                   ↑                     │
                                                   └─ weak, once more ───┘ → report
```

Each command ran in a **new process**, so "resume after a restart" was
real: `start` paused, the process ended, and a separate `resume continue`
process carried on.

| | **A: our runner, extended** | **B: LangGraph** |
|---|---|---|
| Result | Paused, resumed after a restart, looped once, skipped the question when logs existed | Same trace, step for step |
| Code (orchestration only) | 58 lines | 52 lines |
| New packages | 0 | **26**, including `langchain-core`, `langsmith`, `langgraph-checkpoint-postgres`, `psycopg-pool`, `httpx`, `tenacity`, `orjson`, `ormsgpack`, `zstandard` |
| Where state lives | Our job tables (Alembic migrations, readable SQL) | LangGraph's own checkpoint tables, created by `saver.setup()` outside Alembic; state stored as msgpack blobs |
| Pause | A step raises `Pause(question)`; the job becomes `waiting` | `interrupt({...})` inside a node; resume with `Command(resume=answer)` |
| Resume rule | Continue from the saved step | The paused node **runs again from its first line**, so code before `interrupt()` must be safe to repeat |
| Queue, worker, progress UI | Already there | Still needed: LangGraph has no job queue. The worker would call `graph.invoke`, and step progress would have to be copied from the graph into our step rows |
| Offline tests | Plain functions, mock provider | Fine too (in-memory checkpointer) |

The LangGraph version, for reference (the learning goal of the project):

```python
graph = StateGraph(State)
graph.add_node("ask_for_logs", ask_for_logs)          # calls interrupt(...) if no logs
graph.add_conditional_edges("validate", after_validate, ["bump_round", "report"])
graph.add_edge("bump_round", "retrieve")              # the loop
app = graph.compile(checkpointer=PostgresSaver(conn))  # durable pauses
app.invoke(Command(resume="continue"), {"configurable": {"thread_id": job_id}})
```

## Decision

**Option A: extend our own job runner for P5. Don't add LangGraph or
LangChain yet.** Revisit when one of the triggers below appears.

Why:

- **LangGraph saves no code at our size** (52 vs 58 lines). The parts it
  is best at, durable state and resume, are the parts we already have.
- **One source of truth.** With LangGraph, an investigation's state would
  live in two places: its checkpoint tables (blobs, outside our migrations)
  and our job and step rows (what the UI and audit show). Keeping them in
  step is new work and a new kind of bug.
- **Footprint.** 26 new packages in a self-hosted tool that handles
  sensitive logs. One of them is `langsmith`, a hosted tracing client. Its
  tracing is off by default, but it is one environment variable away from
  sending data out.
- **The loop stays bounded by construction** (see the design sketch below).
  The spec wants retries and loops with a cost cap. A fixed, visible list of
  steps is easier to cap, test and explain than a graph with a cycle and a
  recursion limit.

**LangChain:** not adopted. Everything it would offer already exists in
small code of our own:

- the LLM provider interface (ADR 0008);
- PDF/TXT/Markdown loaders (pypdf, ADR 0012);
- the heading-aware splitter and the pgvector retriever (ADR 0011).

Swapping them would add code, not remove it.

### Design sketch for OPS-62 to OPS-64 (non-binding)

- **Branching (OPS-62):** every step gets an optional `should_run(context)`
  that returns a reason to skip, for example "Skipped: no parsed logs". The
  step row is still shown with that reason, so "How it ran" explains every
  path. This generalises today's `rca_v1` skip.
- **Bounded loop (OPS-63):** unrolled, not a cycle. Two extra steps,
  `refine_retrieve` and `refine_analyse`, run only when the first validation
  is weak, and are otherwise skipped with a reason. At most one second pass,
  by construction. A setting can turn it off.
- **Pause and resume (OPS-64):**
  - new statuses: `waiting` for the job, `waiting` for the step;
  - a step raises `Pause(question, options)`, and the runner stores the
    question and marks the job `waiting`;
  - `POST /api/investigations/{id}/answer` stores the engineer's answer
    (audited) and puts the job back in the queue;
  - the existing resume logic continues at that step, which reads the
    answer from `context.state`;
  - a timeout setting turns an unanswered question into "continue without",
    so a job never hangs.

### Revisit LangGraph when

- the investigation needs **parallel branches** (fan-out and fan-in, for
  example querying several monitoring tools at once, P7);
- the **model chooses the next tool** in a loop (agentic tool calling over
  MCP tools, P6), where the path isn't known in advance;
- we need **subgraphs** (an investigation calling a smaller workflow) or
  time-travel debugging of past runs.

Then write a new ADR that supersedes this one, run the same prototype
comparison, and keep the job table as the queue either way.

## Alternatives considered

- **B: LangGraph now.** It works (see the prototype) and is what the spec
  names. Rejected for P5 because of the state duplication, the 26 packages
  and no code saved. It also fits the "learn LangGraph" goal of the project,
  so it is the main alternative the owner may prefer. The cost would be
  roughly:
  - one more story to wire the checkpointer and mirror progress into the
    step rows;
  - making paused nodes safe to re-run.
- **LangGraph without its checkpointer** (graph only, our tables for state):
  most of the duplication goes away, but so does `interrupt()`'s value. It
  becomes a routing library for a graph with seven nodes.
- **Celery or another workflow engine (Temporal, Prefect):** far bigger
  footprint (a broker or server). The adoption rule says no until the job
  table proves insufficient (ADR 0009).

## Consequences

- OPS-62 to OPS-64 extend `app/jobs/registry.py` and `app/jobs/runner.py`.
  They add a migration for the `waiting` statuses, an answer endpoint and
  the UI. No new runtime dependency.
- Steps must stay **safe to re-run**: that's true already, because a retry
  re-runs the failed step. It matters more once jobs pause.
- The fixed step list stays the contract with the UI. Old jobs with an
  older step list keep the existing "created with an older list of steps"
  message.
- Each P5 story runs the evaluation and compares it with the baseline
  above. OPS-65 records the final comparison.
- Had the owner chosen B, this note would have been rewritten as "Accepted:
  LangGraph" and OPS-62 would have added the dependencies with
  their own lock-file change.
