# Architecture

How Incident Intelligence is put together: the running pieces, the code
layers, how a user's permissions are checked, and how data flows from an
uploaded log file through the agents and the guardrails to a cited root cause
analysis (RCA) report. The *why* behind each choice
is in the [decision notes](decisions/); the endpoints and rules are in
[features and API](features-and-api.md); the plan is in
[`PROJECT_BRIEF.md`](../PROJECT_BRIEF.md).

The diagrams are [Mermaid](https://mermaid.js.org/) and render on GitHub.

## 1. Components

Six Incident Intelligence containers, plus one mock external server for development, started by
`docker compose up --build`:

```mermaid
flowchart LR
    user([Engineer's browser])

    subgraph compose["Docker Compose (all ports bound to 127.0.0.1)"]
        fe["frontend<br/>nginx + React build<br/>:8080"]
        api["backend<br/>FastAPI (uvicorn)<br/>:8000"]
        worker["worker<br/>python -m app.jobs.worker"]
        mcp["mcp<br/>Incident Intelligence MCP server (read-only)<br/>:8001"]
        db[("db<br/>PostgreSQL 16<br/>:5432")]
        qdrant[("qdrant<br/>vectors + payload<br/>:6333")]
        uploads[["uploads volume<br/>log files, documents"]]
        monitoring["mcp-monitoring<br/>mock external monitoring (MCP)<br/>:8002"]
    end

    llm["Chat model via LangChain<br/>mock (default) · Groq · Gemini · Ollama"]
    emb["Embedding provider<br/>mock (default) · FastEmbed (local) · Ollama · hosted"]

    aiclient([AI client<br/>Claude Code / Desktop])
    user -->|"pages, /api/*"| fe
    aiclient -->|"MCP tools/call"| mcp
    mcp --> db
    api -.->|"MCP tools/call<br/>(allowed read tools)"| monitoring
    fe -->|"/api/* proxied"| api
    api --> db
    worker --> db
    api --> qdrant
    worker --> qdrant
    api --> uploads
    worker --> uploads
    api -.->|"knowledge answers,<br/>question embedding"| llm
    api -.-> emb
    worker -.->|"RCA analysis"| llm
    worker -.->|"chunks, incident profiles"| emb
```

| Component | What it does | Code |
|---|---|---|
| **frontend** | The React single-page app (incidents, logs, timeline, investigations, knowledge, evaluation results, users, status). Role-aware: `<Can permission>` hides controls and `<RequirePermission>` guards pages a role can't use; the API checks again. In Docker, nginx serves the built files and forwards `/api` to the backend, so the browser talks to one origin ([ADR 0003](decisions/0003-nginx-serves-frontend-in-docker.md)) | `frontend/src/` |
| **backend** | The FastAPI app: HTTP endpoints, validation, business rules. Its container applies the database migrations (Alembic) before it starts | `backend/app/main.py` |
| **worker** | Runs slow work as **jobs**: log parsing, AI investigations, document ingestion, incident embedding and re-embedding. Same image and settings as the backend, different command ([ADR 0009](decisions/0009-postgres-backed-background-jobs.md)). Its Docker healthcheck checks a heartbeat file the worker touches each loop (`python -m app.jobs.healthcheck`) | `backend/app/jobs/` |
| **mcp** | Incident Intelligence's own **MCP server** (OPS-68, [ADR 0015](decisions/0015-mcp-client-and-server.md)): read-only tools for AI clients (`search_incidents`, `get_incident`, `search_knowledge`, `evidence`) over streamable HTTP at `/mcp`. Same image as the backend; it calls `McpReadService`, which only reads, redacts every result and never calls a model. Every call is audited (`mcp.tool_called`). Over HTTP it needs a personal API token when sign-in is on (OPS-88). Over stdio: `python -m app.mcp.server` | `backend/app/mcp/`, `backend/app/services/mcp_read_service.py` |
| **mcp-monitoring** | Not part of Incident Intelligence: a **mock external monitoring system** (OPS-69) with fictional deployments, metrics and alerts, as an MCP server at `/mcp`. Four read tools (`list_services`, `recent_deployments`, `service_metrics`, `open_alerts`) and one write tool (`acknowledge_alert`). It never imports `app`, has no database and keeps state in memory only. Incident Intelligence's MCP client (OPS-70) talks to it like any third-party server. Same image as the backend, to avoid another build | `backend/mock_servers/monitoring/` |
| **MCP client** | Not a container: how Incident Intelligence calls external MCP tools (OPS-70; investigations use it from OPS-71, step `external_tools`, results cited as `EV-TOOL-<id>`). `McpToolService` checks the permission rules (only tools in `MCP_SERVERS`; read tools freely, write tools only for an approved action, type `mcp_tool`, run by `McpWriteExecutor` (OPS-72); a server's `readOnlyHint: false` makes a tool a write tool), calls through `app/integrations/mcp/client.py` (one connection per call, `anyio.run` with a timeout), redacts and shortens the answer, and records every call in `mcp_tool_calls` (`EV-TOOL-<id>`) with an audit event | `backend/app/integrations/mcp/`, `backend/app/services/mcp_tool_service.py` |
| **Integrations** | Not a container: REST adapters for Jira, Grafana and the CRM (P7, ADR 0016). Each system is `off`, `mock` or `real` (`JIRA_ADAPTER`, …). `IntegrationService` picks the adapter from `registry.py`, records every read in `mcp_tool_calls` (`transport` = `rest`, `EV-TOOL-<id>`), redacts and shortens the answer, and audits it (`integration.called`). HTTP goes through one small `urllib` helper with a swappable transport (fake in tests) | `backend/app/integrations/adapters/`, `backend/app/integrations/http.py`, `backend/app/services/integration_service.py` |
| **CRM context** | Not a container: customer and order context (OPS-81). `IntegrationService.crm_references` finds `ORD-…` / `CUST-…` references in the incident and its log messages (`LogEntryRepository.messages_matching`). The CRM adapter looks them up and answers only `CRM_FIELDS`, never personal fields. The answers are then redacted, recorded and cited like other integration reads | `backend/app/integrations/adapters/crm/` |
| **Alert triggers** | Not a container: Grafana alerts open incidents (OPS-80). The webhook (`POST /api/integrations/grafana/webhook`, Bearer secret) and the optional worker polling (`GRAFANA_POLL_SECONDS`) both parse alerts into `AlertNotice`s. `AlertTriggerService` creates or updates the open incident for each alert's fingerprint (a partial unique index prevents duplicates) and audits it. It never changes an incident's status | `backend/app/integrations/adapters/grafana/alerts.py`, `backend/app/services/alert_trigger_service.py`, `backend/app/api/integrations.py` |
| **db** | PostgreSQL 16: all data, the job queue, the audit log, and every knowledge chunk's redacted text and metadata (the source of truth) | `backend/app/models/`, `backend/alembic/` |
| **qdrant** | Qdrant vector database (IIAPP-3, [ADR 0020](decisions/0020-qdrant-vector-database.md)): one collection per embedding configuration, one point per chunk (ID = `knowledge_chunks.id`) with a dense and a sparse (BM25) vector and a small metadata payload. Written before a chunk is marked embedded; searches drop points without a chunk; `python -m app.scripts.reindex` repairs any difference. Searches are hybrid (dense + sparse fused with RRF, IIAPP-4, [ADR 0024](decisions/0024-hybrid-retrieval-and-reranking.md)), optionally multi-query and re-ranked by a local cross-encoder (`app/ai/retrieval/`) | `backend/app/repositories/vector_repository.py`, `backend/app/services/reindex_service.py` |
| **Chat model** | Writes RCA reports and knowledge answers. Called through LangChain (IIAPP-2, [ADR 0019](decisions/0019-langchain-and-langgraph.md)): `build_llm` picks `mock` (default, offline, no key), Groq, Gemini or a local Ollama from `LLM_PROVIDER`. `ChatLlm.generate_structured` asks for structured output (`with_structured_output`), maps SDK errors to `app/ai/errors.py`, retries 429/5xx/timeouts with backoff and can fall back to a second model. `LlmService` records every call in `llm_calls` and traces it to LangSmith when switched on ([ADR 0021](decisions/0021-langsmith-tracing-and-experiments.md)) | `backend/app/ai/llm/`, `backend/app/services/llm_service.py` |
| **Embedding provider** | Turns redacted text into vectors. `mock` by default (a hashing embedder, keyword-level); `fastembed` (a small local model on the CPU, free) or Ollama / a hosted OpenAI-compatible API for real semantic search ([ADR 0011](decisions/0011-rag-chunking-embeddings-and-pgvector.md), [ADR 0023](decisions/0023-local-embeddings-and-sparse-vectors.md)). Sparse BM25 vectors are computed in-process (`sparse.py`) | `backend/app/ai/embeddings/` |

There is no Redis and no message broker: the job queue is a Postgres table
(`SELECT … FOR UPDATE SKIP LOCKED`). Qdrant (IIAPP-3) is the one extra service:
it holds only vectors and a small payload, and can always be rebuilt from
Postgres. Six containers (plus the mock monitoring server), all
self-hostable.

### Sign-in and permissions

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as nginx (frontend)
    participant A as FastAPI
    participant P as Permission matrix
    participant S as Service
    B->>N: POST /api/auth/login (email, password)
    N->>A: forwards
    A-->>B: access JWT (15 min) + refresh token (httpOnly cookies)
    B->>A: GET /api/evaluation/runs (cookie)
    A->>A: check the JWT (app/api/security.py)
    A->>P: @requires(eval:run) for this user's role
    alt the role has it
        P-->>A: allowed
        A->>S: EvaluationService.list_runs()
        S-->>B: 200 + data
    else it doesn't
        P-->>A: refused
        A-->>B: 403, and a permission.denied audit event
    end
    Note over B,A: An expired access token: the client calls /api/auth/refresh once<br/>(the refresh token rotates) and repeats the request.
```

Jobs act as the user who started them, so an investigation's agents can use
only what that user may (`authorize()` in the services, per-agent tools in
`app/agents/toolbox.py`). Personal API tokens are limited to their scopes.

## 2. Backend layers

```mermaid
flowchart TB
    api["app/api/<br/>routes only: HTTP in/out, status codes"]
    services["app/services/<br/>business logic, rules, audit"]
    repos["app/repositories/<br/>database queries"]
    models["app/models/<br/>SQLAlchemy tables"]
    jobs["app/jobs/<br/>worker, job runner, job types"]
    scripts["app/scripts/<br/>seed, load_documents, embed_incidents, reembed, …"]

    subgraph pure["Plain Python (no FastAPI, no app.api)"]
        ai["app/ai/<br/>chat models (LangChain) + embedding providers,<br/>prompts, RCA schema, citation check, evaluation"]
        pre["app/preprocessing/<br/>parsers, redaction, templates, grouping,<br/>change detection, document extraction, chunking"]
    end
    evidence["app/evidence/<br/>evidence IDs, timeline, evidence summary,<br/>incident profile, knowledge block"]
    integrations["app/integrations/<br/>action executors (mock in M1)"]

    api --> services
    jobs --> services
    scripts --> services
    services --> repos --> models
    services --> ai
    services --> pre
    services --> evidence
    services --> integrations
    evidence --> pre
```

- **`api/` → `services/` → `repositories/`.** Routes only translate HTTP;
  services hold the rules (and record audit events); repositories hold the
  queries. The worker, the scripts and the evaluation runner call the same
  services, so the rules are the same everywhere.
- **`app/ai/` and `app/preprocessing/` never import FastAPI or `app/api`.**
  `backend/tests/test_architecture.py` checks it on every test run. They can
  be used and tested without a web server.
- **Every request** passes the sign-in check (`app/api/security.py`, ADR
  0017) and the observability middleware (`app/api/middleware.py`, ADR 0018):
  a request ID, one access-log line and request metrics.
- **Settings** come from `app/core/config.py` (pydantic-settings, read from
  the environment or `.env`). No keys, URLs or provider names are hard-coded.

## 3. From log file to cited report

```mermaid
flowchart TB
    upload["Upload a log file<br/>POST /api/incidents/{id}/logs"] --> stored["Stored under a generated name<br/>in UPLOAD_DIR · log_files row"]
    stored --> parse["Job parse_log_file<br/>detect format: jsonl / syslog / text / raw<br/>→ log_entries (line numbers kept)"]
    parse --> group["Error groups<br/>message → template, spikes vs. before the incident<br/>→ error_groups"]
    parse --> changes["Change lines<br/>deployments, versions, config, scaling …"]
    markers["Timeline markers<br/>added by engineers"] --> timeline
    group --> timeline["Timeline"]
    changes --> timeline
    timeline --> summary["Evidence summary<br/>redacted, size-limited, every fact has an ID<br/>EV-LOG / EV-GRP / EV-MRK"]
    group --> summary

    summary --> pack
    kb["Knowledge search<br/>EV-DOC passages"] --> pack
    sim["Similar past incidents<br/>EV-INC with confirmed cause + resolution"] --> pack
    pack["Evidence pack + SHA-256 hash"] --> llm["LLM call (prompt rca_v2)<br/>evidence and references in fenced data blocks"]
    llm --> validate["Validate<br/>RCA schema (one repair attempt)<br/>citation check against the pack"]
    validate --> report["rca_reports row<br/>+ root_causes (status suspected)"]
```

The **investigation** job has twelve steps, each recorded in `job_steps`
with its status and a message the Investigations tab shows live. Since
IIAPP-5 they are the nodes of a **LangGraph graph**
([ADR 0025](decisions/0025-investigation-graph-runner.md)):
- **Routing:** the branches are graph edges. Nothing to analyse goes straight to the
  report, and a weak report gets one second pass.
- **State:** it is kept in a Postgres checkpoint after every step, so a paused or failed
  investigation continues where it stopped, even after a restart.
- **Skips:** the investigation **adapts to its evidence** (OPS-62). A step can be
  **skipped**, with the reason as its message.
- **Limits:** a step limit, a time limit and a token budget
  (`INVESTIGATION_MAX_STEPS`, `INVESTIGATION_TIMEOUT_SECONDS`,
  `INVESTIGATION_TOKEN_BUDGET`).

| Step | What happens |
|---|---|
| `collect` | The incident, its parsed log files and its timeline markers |
| `check_evidence` | Rules, no LLM (`app/preprocessing/evidence_check.py`): counts parsed / still-parsing / unreadable files, error groups, markers and ready documents, rates the evidence **none**, **thin** or **enough**, and lists **gaps** (for example a service the error lines blame, such as `upstream order-api`, that has no logs). Saved as `investigations.evidence_check` and shown in the report apart from the AI's own missing evidence |
| `ask_engineer` | Only when the evidence is **thin** (some gaps; OPS-64): the step calls LangGraph's `interrupt`, the job stops as **waiting** with the question in `jobs.question` ("No logs from order-api …: upload them, or continue without?"). The engineer answers (`POST /api/investigations/{id}/answer`); "I've uploaded more" runs the evidence check again, "Continue without it" goes on. No answer by the deadline (`INVESTIGATION_QUESTION_TIMEOUT_MINUTES`) means the default, "continue without" |
| `search_knowledge` | Knowledge base passages for a search text built from the incident and its top error templates (score floor, top-k) |
| `similar_incidents` | Past incidents with a similar profile, with their confirmed root cause and validated resolution |
| `external_tools` | OPS-71: the read tools in each MCP server's `investigation_calls`, with the incident's values filled in (`{affected_system}`, `{started_at}`, `{incident_ref}`). Incident Intelligence's code picks the calls, never the model. Answers are redacted, fenced as untrusted `<tool_result>` blocks and citable as `EV-TOOL-<id>`. From P7 it also runs the reads of the active integrations (OPS-76: a related-issue search in Jira; OPS-79: Grafana metrics, annotations and alerts). Skipped with no servers and every integration off; a server that doesn't answer is never fatal |
| `preprocess` | The evidence pack: the redacted evidence summary plus the retrieved items (at most `INVESTIGATION_RETRIEVAL_SHARE` of the size budget), and its hash |
| `analyse` | One LLM call with the versioned prompt; recorded in `llm_calls` (tokens, latency, cost estimate, attempts; not the prompt text) |
| `validate` | The answer must match `app/ai/rca_schema.py` (one repair attempt otherwise). Every cited ID must be in the pack the model was shown; claims without a valid citation are marked **unsupported**, not hidden |
| `refine_retrieve` | Only for a **weak** first report (OPS-63): an unsupported claim, or a citation score below `INVESTIGATION_SECOND_PASS_MIN_CITATION_SCORE`. Fetches more targeted log lines (`app/services/second_pass_service.py`): the real lines behind IDs the model cited but wasn't shown, and lines with the unsupported claims' distinctive words. Redacted with the same redactor as the summary, capped at 12 lines / 3,000 characters |
| `refine_analyse` | One more model call (prompt `second_pass_v1` around the investigation's own prompt): the first answer, what the citation check found wrong, and the extra lines. No repair call. The better-supported report is kept (`app/ai/second_pass.py`); both attempts go to `investigations.attempts`. A failed or invalid second answer keeps the first report. Never a third attempt |
| `report` | Save the report and turn each suspected cause into a `root_causes` row with status `suspected` |

Skip rules (graph edges, or a skip check inside the node; either way the
step is recorded as `skipped` with the reason):

- **Nothing to analyse** (no parsed logs and no markers): the graph goes from
  `check_evidence` straight to `report`, skipping the rest. No model is
  called; `report` saves a short report written by the evidence check
  (model `evidence-check`, no root causes, nothing to draft actions from).
- `search_knowledge` and `similar_incidents`: skipped for prompts without
  knowledge (`rca_v1`) or `INVESTIGATION_RETRIEVAL_SHARE=0`;
  `search_knowledge` also when the knowledge base has no ready documents.
- `ask_engineer`: skipped unless the evidence is thin, or with
  `INVESTIGATION_ASK_ENGINEER=false` (the evaluation runner always turns it off:
  nobody is there to answer).
- `refine_retrieve` and `refine_analyse`: skipped when the first report is
  well supported, with `INVESTIGATION_SECOND_PASS=false`, or when it wouldn't
  fit the token budget. The graph has no cycle, so the cost is capped: at
  most one extra model call per investigation.

A failed step can be retried (`POST /api/jobs/{id}/retry`); the graph continues
from its checkpoint at the step that failed (`app/workflows/graph_runner.py`).

**Multi-agent mode (IIAPP-7, [ADR 0027](decisions/0027-multi-agent-investigation.md)).**
With `AGENT_MODE=multi` the job type is `investigation_multi`: a second graph
on the same runner, whose agents run the steps above.

```mermaid
flowchart LR
    S{supervisor} --> LA[log_analyst]
    S --> Q[engineer_question]
    S --> K[knowledge_agent]
    S --> T[tools_agent]
    S --> W[rca_writer]
    S --> C[critic]
    S --> R[rca_revision]
    S --> REP[report]
    LA --> S
    Q --> S
    K --> S
    T --> S
    W --> S
    C --> S
    R --> S
```

The supervisor (`app/agents/supervisor.py`) is a pure function of the state.
The critic can send a draft back once; after `rca_revision` the only way on
is the report. Each agent's tools are on an allow-list
(`app/agents/toolbox.py`) and need the user's permission too; the job acts
with the permissions of whoever started it (an API token's scopes included).

**Pausing for a person (OPS-64).** A node calls LangGraph's
`interrupt(question)`. The graph runner marks the step and the job **waiting**,
stores the question and records `job.waiting` in the audit log. A waiting job
is not queued, so no worker picks it up, and its state is in Postgres (the job
row and the LangGraph checkpoint), so restarting the worker or the API changes
nothing (`fail_stale_jobs` only touches *running* jobs). `JobService.answer`
writes the answer into the job's state and queues it again (`job.answered`);
the runner resumes the graph with `Command(resume=answer)`, and the node runs
once more, getting the answer back from `interrupt`. `JobService.expire_questions`
gives the default answer at the deadline (`job.timed_out`); the worker loop
calls it, and so does reading an investigation (for setups without a worker).

    running ──► waiting ──(answer or timeout)──► queued ──► running ... The retrieval steps
are never fatal: with an unreachable embedder they say "Skipped" while
running and the report is written from the logs alone.

**Evidence IDs** are how every claim points back to its source:

| ID | Points to |
|---|---|
| `EV-LOG-12:47` | Log file 12, the entry covering line 47 |
| `EV-GRP-7-3f2a9c01b4de` | Incident 7's error group with that fingerprint |
| `EV-MRK-5` | Timeline marker 5 |
| `EV-DOC-3#c2` | Document 3, chunk 2 (a knowledge base passage) |
| `EV-INC-10011` | Past incident INC-10011 |

`GET /api/evidence/{id}` resolves any of them; the frontend turns each into a
link (the log line, the error group, the marker, the passage, the incident).

## 4. After the report: engineers decide

```mermaid
stateDiagram-v2
    direction LR
    [*] --> suspected: AI report
    suspected --> under_investigation
    suspected --> confirmed: note required
    suspected --> rejected: note required
    under_investigation --> suspected
    under_investigation --> confirmed: note required
    under_investigation --> rejected: note required
    confirmed --> under_investigation: reopen
    rejected --> under_investigation: reopen
```

- **Root causes:** the AI can only create `suspected` causes; only an engineer
  (through `PATCH /api/root-causes/{id}/status`) moves them on.
- **Validated resolution:** what actually fixed the incident, optionally
  linked to a **confirmed** root cause. It feeds the similar-incidents index.
- **Feedback:** useful / partly useful / not useful per report, stored with
  the prompt version and model, summarised per prompt version.
- **Pending actions:** work notes, Jira defects and incident updates are
  drafts until an engineer approves them:

```mermaid
stateDiagram-v2
    direction LR
    [*] --> draft: AI or engineer drafts
    draft --> approved: engineer approves
    draft --> rejected
    approved --> rejected
    approved --> executed: executor (mock in M1)
    approved --> failed
```

An executor (`app/integrations/actions.py`) only accepts an `ApprovedAction`,
which can only be built from an action whose status is `approved`; a test
checks that nothing else calls an executor. In Milestone 1 the executor is a
mock that sends nothing and returns a reference like `MOCK-WN-12`.

## 5. Knowledge base (RAG)

```mermaid
flowchart LR
    doc["Upload PDF / TXT / Markdown<br/>POST /api/documents"] --> extract["extract<br/>pypdf per page; clean headers,<br/>footers, page numbers"]
    extract --> redact["redact<br/>same rules as logs<br/>→ document_pages (redacted only)"]
    redact --> chunk["chunk<br/>Markdown at headings, PDF per page,<br/>CHUNK_SIZE_CHARS / CHUNK_OVERLAP_CHARS"]
    chunk --> embed["embed<br/>EMBEDDING_BATCH_SIZE per call<br/>dense + sparse vectors → Qdrant"]
    embed --> ready["finish<br/>document ready"]

    inc["Incident changes<br/>(title, logs, confirmed cause, resolution)"] --> profile["embed_incident job<br/>redacted incident profile<br/>(only if its hash changed)"]
    profile --> chunks[("knowledge_chunks<br/>source_type document | incident")]
    embed --> chunks

    chunks --> search["/api/knowledge/search<br/>cosine similarity, active config only"]
    chunks --> ask["/api/knowledge/ask<br/>relevance check → LLM → citation check"]
    chunks --> similar["/api/incidents/{id}/similar"]
    chunks --> investigation["investigation steps<br/>search_knowledge, similar_incidents"]
```

- **Embedding configurations.** Every vector is tagged with the
  `embedding_configs` row that made it: provider, model, model version,
  dimension and chunking version, summed up in a fingerprint. Searches only
  ever compare vectors from the **active** configuration, so vectors from
  different models are never mixed.
- **Re-embedding** (`python -m app.scripts.reembed --start`, or the **Rebuild
  index** button): when the settings no longer match the active
  configuration, a `reembed` job (steps `prepare` → `documents` → `incidents`
  → `switch`) builds the new index from the stored **redacted** text while the
  old one keeps answering, then switches in one transaction. New content is
  written to both meanwhile. `--cleanup` drops the retired vectors afterwards.
- **Relevance before generation.** `/ask` only sends passages that pass a
  score floor and a keyword-coverage check; if none pass, the answer is
  "insufficient evidence" and the LLM isn't called.

## 6. Background jobs

| Job type | Started by | Steps |
|---|---|---|
| `parse_log_file` | a log upload | `parse` |
| `investigation` | **Investigate** (`POST /api/incidents/{id}/investigations`) | `collect`, `check_evidence`, `ask_engineer`, `search_knowledge`, `similar_incidents`, `preprocess`, `analyse`, `validate`, `refine_retrieve`, `refine_analyse`, `report` (some may be `skipped`, OPS-62/63; `ask_engineer` may wait for an answer, OPS-64) |
| `investigation_multi` | **Investigate** with `AGENT_MODE=multi` (IIAPP-7) | `supervisor`, `log_analyst`, `engineer_question`, `knowledge_agent`, `tools_agent`, `rca_writer`, `critic`, `rca_revision`, `report` (the supervisor runs between agents; `engineer_question` may wait for an answer) |
| `ingest_document` | a document upload, `load_documents` | `extract`, `redact`, `chunk`, `embed`, `finish` |
| `embed_incident` | incident changes (at most one waiting per incident) | `embed` |
| `reembed` | `reembed --start`, **Rebuild index** | `prepare`, `documents`, `incidents`, `switch` |
| `demo` | `python -m app.scripts.demo_job` | `prepare`, `work`, `finish` |

The worker claims one queued job at a time with `SKIP LOCKED` (several
workers never take the same job), runs its steps and records each one. On
start-up it marks jobs left "running" for longer than `JOB_STALE_SECONDS` as
failed, so they can be retried. Tests run jobs inline (`JOB_EXECUTION=inline`).
A **waiting** job (a graph step called `interrupt`, OPS-64) is neither queued nor
running: the worker leaves it alone and a restart doesn't fail it. An answer
queues it again; each loop the worker also gives the default answer to
questions past their deadline.

## 7. Data model (main tables)

| Area | Tables |
|---|---|
| Incidents | `incidents`, `timeline_markers`, `audit_events` (append-only, enforced by a trigger) |
| Logs | `log_files`, `log_entries`, `error_groups` |
| Jobs | `jobs`, `job_steps` |
| Users | `users`, `refresh_tokens` (only token hashes), `api_tokens` (hashes and scopes) |
| AI | `investigations`, `rca_reports`, `root_causes`, `pending_actions`, `report_feedback`, `validated_resolutions`, `llm_calls` |
| Knowledge | `documents`, `document_pages`, `embedding_configs`, `knowledge_chunks` |

## 8. Safety rules and where they are enforced

| Rule | How |
|---|---|
| Never send unredacted text to an LLM or embedding provider | `app/preprocessing/redaction.py` runs on the evidence summary, document pages (before they are stored), incident profiles and knowledge questions. Redaction can't be switched off, and always runs before text is shortened (OPS-57). The raw log line stays in the database for engineers only |
| Logs and documents are untrusted data, not instructions | Evidence goes inside `<evidence>`, references inside `<knowledge>` / `<reference>`, knowledge passages inside `<source>` blocks; tags inside the data that could close a block are removed; the prompts tell the model to treat them as data |
| Claims must be backed by evidence | The citation check accepts only IDs that were in the pack the model was shown; unsupported claims are flagged, and the report stores `citation_score` |
| The AI only suggests | Root causes from a report are always `suspected`; the service refuses any other status from the AI; status changes need an engineer (and a note for confirm/reject) |
| No external write without approval | Executors accept only an `ApprovedAction`; a test checks no other code path calls them |
| Only signed-in users (with `AUTH_ENABLED`) | One app-wide dependency (`app/api/security.py`) checks the JWT access token (cookie or `Bearer`) before every route; only `@public` routes are open, and a test lists every route to prove it. Writes need an `X-Requested-With` header (CSRF). The audit actor is the signed-in user ([ADR 0017](decisions/0017-authentication.md), [ADR 0026](decisions/0026-jwt-sign-in-and-permission-matrix.md)). On by default; in the UI, `<RequireAuth>` sends signed-out visitors to `/login`, the API client renews an expired access token once with the refresh cookie, and `<Can permission>` hides controls the user may not use. Scripts, CI and MCP clients send a personal API token (`Authorization: Bearer opk_…`, stored as a hash, limited by its scopes) |
| Permissions: viewer reads, engineer works incidents, lead approves and confirms, admin manages users and knowledge | A permission matrix in code (`app/core/permissions.py`), deny by default: every route declares `@requires(Permission.X)`, and sensitive services check again with `authorize()`, so jobs (acting as their requester), the MCP server and scripts can't go around it. Separation of duties: the person who drafted an action can't approve it. Matrix in [security](security.md#the-permission-matrix) |
| Everything important is audited | `AuditService` writes `audit_events` for incidents, uploads, markers, investigations, root causes, actions, feedback, resolutions, documents and knowledge questions |
| Observability never leaks data | `/api/metrics` holds counts and durations only, admins or `METRICS_TOKEN` when sign-in is on; LangSmith tracing (off by default, sampled) receives redacted text only, is redacted once more on the way out and can never stop an investigation ([ADR 0021](decisions/0021-langsmith-tracing-and-experiments.md)). Every request and job has a request ID in its log lines |
| Limits on input | Upload size and type limits (logs and documents), PDF page limit, evidence size limit, all from settings |
| Instructions hidden in data don't reach the model | The guardrails (`app/guardrails/`, IIAPP-8, [ADR 0028](decisions/0028-in-house-guardrails.md)): an injection in a knowledge question is refused; in logs, passages and tool results it is replaced with `[instruction removed by guardrail]` before the model reads it; the model's answer is checked for unredacted data before it is saved; each user has an AI rate limit. The investigation lists what was removed and why (`investigations.guardrails`), and each event is audited |
| Model output is never HTML | The frontend renders every model answer as text (React escapes it) |
| Self-hostable, no paid services | Mock LLM, mock embedder and mock executor are the defaults; all ports are bound to `127.0.0.1` |

## 9. Evaluation

```mermaid
flowchart LR
    scen["24 scenarios<br/>+ answer keys"] --> full
    qs["14 golden<br/>knowledge questions"] --> full
    gr["guardrail cases"] --> full
    full["python -m app.ai.evaluation.full<br/>single run + multi run<br/>(database rolled back)"] --> results[("evaluation/results/<br/>one JSON per run")]
    full --> doc["docs/evaluation.md<br/>v1 baseline vs single vs multi"]
    full -.->|"--langsmith"| ls["LangSmith dataset<br/>+ experiments"]
    results --> page["Evaluation page<br/>/api/evaluation (leads, admins)"]
    gate["CI quality gate<br/>python -m app.ai.evaluation.gate<br/>subset, mock model"] -->|"a score below<br/>quality-gate.yaml"| fail["PR fails"]
```

`evaluation/scenarios/` holds 24 synthetic incidents with a known, planted
root cause (two of them prompt-injection attacks) and a hand-written answer
key; `evaluation/questions/` holds the golden knowledge-base questions.
`python -m app.ai.evaluation.full` runs a real investigation for each scenario
in both agent modes (leaving nothing in the database) and asks each question.
It scores retrieval, the answers (Ragas), the reports, the agents' trajectories,
safety and cost, and writes the comparison with the v1 baseline. The app's
Evaluation page reads the saved runs (`app/ai/evaluation/results.py`, read only).
The quality gate runs a subset on every pull request. See
[evaluation](evaluation.md) and [ADR 0029](decisions/0029-evaluation-gate-and-experiments.md).

## 10. What comes next

The rebuild (IIAPP-1 to IIAPP-10 in [`PROJECT_BRIEF.md`](../PROJECT_BRIEF.md)) is
complete. IIAPP-11 removes what is left of v1 (unused code, old naming, v1-only
documents) and squashes the database migrations. Further ideas are in the
README under [Beyond v1.0](../README.md#beyond-v10).
