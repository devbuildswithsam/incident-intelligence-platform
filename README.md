# Incident Intelligence AI-Powered Platform

[![CI](https://github.com/devbuildswithsam/incident-intelligence-platform/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devbuildswithsam/incident-intelligence-platform/actions/workflows/ci.yml)

**AI copilot for production incident investigation, with evidence-backed root cause analysis.**
Open-source · Self-hostable · Human-supervised

Incident Intelligence helps support and operations engineers investigate
production incidents. It brings incidents, logs, documents and past resolutions
into one place, prepares and **redacts** the evidence, and drafts root cause
analysis (RCA) reports in which every finding links back to the evidence behind it.

Engineers stay in control. The AI can only *suggest* root causes (status
**Suspected**). Only an engineer can confirm or reject one, and nothing is
written to an external system without an **approved** action.

> **Origin.** Incident Intelligence started from
> [OpsPilot AI v1.0.0](https://github.com/devbuildswithsam/opspilot-ai) and was
> rebuilt around five pillars (see [`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)):
> - **Agentic AI:** LangChain + LangGraph; one investigator agent, or a supervisor with
>   specialist agents (log analyst, knowledge, tools, RCA writer, critic), each limited to
>   its own tools (`AGENT_MODE`; ADRs 0019, 0025, 0027).
> - **Advanced RAG:** Qdrant, hybrid search (dense + sparse), query rewriting and
>   re-ranking (ADRs 0020, 0023, 0024).
> - **Evaluation:** one command compares the [v1 baseline](evaluation/baseline-v1/), the
>   single agent and the multi-agent ([results](docs/evaluation.md)), a results page in the
>   app, Ragas, LangSmith experiments, and a CI quality gate that fails a PR on a drop (ADR 0029).
> - **Security:** guardrails against direct and indirect prompt injection (0 false positives
>   on 9,133 ordinary texts; ADR 0028), an output check for unredacted data, per-user AI rate
>   limits, supply-chain scanning in CI, audit.
> - **Authentication and authorization:** JWT sign-in with refresh tokens, four roles with a
>   permission matrix, separation of duties, agents that act only with the user's permissions
>   (ADR 0026).
>
> It runs fully locally with mock providers and synthetic data. It is a learning and
> portfolio project, not hardened production software: see [Limitations](#limitations).

**Contents:** [Features](#features) · [How it works](#how-it-works) ·
[Quick start](#quick-start) · [Troubleshooting](#troubleshooting) · [Use a real LLM](#use-a-real-llm-optional) ·
[MCP](#use-incident-intelligence-from-an-ai-client-mcp) ·
[Configuration](#configuration) · [Sample data and scripts](#sample-data-and-scripts) ·
[Evaluation](#evaluation) · [Limitations](#limitations) · [Roadmap](#roadmap) ·
[Documentation](#documentation) · [Contributing](#contributing)

![RCA report with clickable evidence citations](docs/screenshots/07-rca-report.png)

| Log error groups | Knowledge base answer | The investigation asks (v0.2.0) |
|---|---|---|
| [![Logs with error groups](docs/screenshots/03-logs-error-groups.png)](docs/screenshots/03-logs-error-groups.png) | [![Cited knowledge answer](docs/screenshots/12-knowledge-answer.png)](docs/screenshots/12-knowledge-answer.png) | [![Waiting for you: upload more or continue without it](docs/screenshots/16-waiting-for-you.png)](docs/screenshots/16-waiting-for-you.png) |

**[Watch the OpsPilot v1 demo video](https://github.com/devbuildswithsam/opspilot-ai/releases/download/v1.0.0/opspilot-ai-v1.0.0-demo.webm)**
(v1.0.0, about 2 min, captions) · all 29 screenshots: [`docs/screenshots/`](docs/screenshots/).
To try it yourself in ten minutes, follow the [demo script](docs/demo-script.md).

## Features

- **Incident management:** create, search, filter and edit incidents; every
  change is recorded in an append-only audit log.
- **Log analysis:** upload log files (JSON lines, syslog, Java-style text or
  anything else); they are parsed in the background, grouped into distinct
  errors with spike detection, and turned into a timeline with the changes
  found in the logs (deployments, config changes, scaling …) and markers
  engineers add.
- **Redaction:** emails, phone numbers, card numbers, tokens, secrets (and
  optionally IPs) are replaced with placeholders before any text reaches an
  LLM or embedding provider. Always on; extendable with your own rules.
- **AI investigation:** one click runs a background job with live progress:
  collect → check evidence → (ask you) → search knowledge → similar incidents →
  preprocess → analyse → validate → (second pass) → report. It **adapts to
  the evidence**: steps that aren't needed are skipped with the reason, an
  incident with nothing to analyse gets an honest "upload these logs" report
  without a model call, and the evidence check lists gaps such as a blamed
  service without logs. A **weak report** (claims without valid citations)
  gets exactly one second pass with more targeted log lines; the better one
  is kept and both attempts are shown. When evidence is missing (say, the
  upstream service's logs), it **stops and asks you**: upload them, or
  continue without. It waits safely across restarts, and continues without
  after a timeout, so it never hangs. The report (summary, timeline, findings,
  suspected causes, missing evidence, recommended checks) cites evidence IDs,
  and every citation is checked against what the model was actually shown.
- **Evidence you can click:** `EV-LOG-12:47` opens the log line,
  `EV-GRP-…` the error group, `EV-MRK-…` the marker, `EV-DOC-3#c2` the
  document passage, `EV-INC-10011` the past incident.
- **Human review:** root cause statuses (suspected → under investigation →
  confirmed / rejected, with a note), feedback per report and prompt version,
  and a validated resolution per incident.
- **Approved actions only:** the AI drafts a work note and a Jira defect;
  an engineer edits, approves and sends them. In Milestone 1 the executor is
  a mock that sends nothing.
- **Knowledge base (RAG):** upload SOPs, guides and past RCA reports (PDF,
  TXT, Markdown); ask questions and get answers that cite their passages, or
  "insufficient evidence" when nothing relevant exists. Similar past incidents
  with their confirmed causes and resolutions are found automatically and
  used in investigations.
- **Agents you can follow:** in multi-agent mode a supervisor hands the work
  to specialist agents; the investigation's steps show which agent did what and
  which tools it may use. A critic reviews every draft report.
- **Guardrails:** prompt-injection attempts in logs, documents and tool
  results are removed before the model sees them, and the report is checked
  for unredacted data; the investigation shows what was blocked and why.
- **Roles:** viewers read, engineers investigate and draft actions, leads
  confirm root causes and approve other people's actions, admins manage users.
  The UI hides what a role can't do, and the API refuses it.
- **Evaluation:** 24 synthetic scenarios with a planted root cause and an
  answer key (two of them prompt-injection attacks) and 14 golden
  knowledge-base questions. One command scores investigations, retrieval,
  answers (Ragas), agents, safety and cost; leads and admins see the results
  on the **Evaluation** page.
- **MCP server (read-only):** AI clients such as Claude Code can search
  Incident Intelligence's incidents, reports and knowledge base through MCP; results are
  redacted and every call is audited (see [MCP](#use-incident-intelligence-from-an-ai-client-mcp)).
- **External tools through MCP:** Incident Intelligence calls tools on configured MCP
  servers (a mock monitoring server in Docker) under its own rules: only
  listed tools; read tools feed investigations as cited evidence
  (`EV-TOOL-…`, for example "release 3.8.0 deployed five minutes before the
  errors"); write tools (acknowledge an alert) run only as approved actions.
- **Integrations (P7, ADR 0016):** Jira, Grafana and a CRM, each `off`,
  `mock` (fictional data, Docker's default) or `real`. Investigations cite
  related past Jira issues, the affected system's Grafana metrics,
  deployments and alerts, and the orders and customers the incident names.
  An approved defect creates the issue in your Jira test project. A Grafana
  alert opens an incident by webhook (or polling), without duplicates. CRM
  answers carry only allowlisted fields: never names, emails or phones.
  Set-up guides: [docs/development.md](docs/development.md).
- **Provider-flexible and offline by default:** a built-in mock LLM and mock
  embedder; any OpenAI-compatible API (Gemini, Groq) or a local Ollama when you
  want real answers.

## How it works

```mermaid
flowchart LR
    browser([Browser]) --> fe["frontend<br/>React, served by nginx<br/>:8080"]
    fe -->|"/api"| api["backend<br/>FastAPI<br/>:8000"]
    api --> db[("PostgreSQL 16")]
    api --> qdrant[("Qdrant<br/>vectors")]
    worker["worker<br/>background jobs"] --> db
    worker --> qdrant
    api -.-> llm["LLM / embedding provider<br/>mock by default"]
    worker -.-> llm
```

```mermaid
flowchart LR
    logs["Log files"] --> parse["Parse, group errors,<br/>build timeline"]
    parse --> redact["Redact"]
    kb["Documents and<br/>past incidents"] --> retrieve["Retrieve<br/>(Qdrant)"]
    redact --> pack["Evidence pack<br/>every fact has an ID"]
    retrieve --> pack
    pack --> llm["LLM"]
    llm --> check["Validate schema<br/>and citations"]
    check --> report["Cited RCA report<br/>causes: Suspected"]
    report --> human["Engineer reviews,<br/>confirms, approves actions"]
```

The backend is layered (`api/` → `services/` → `repositories/`); the AI and
preprocessing code is plain Python with no web framework. Slow work runs as
jobs in a Postgres-backed queue, so there is no Redis or broker. Full
picture, data flows and safety rules: [docs/architecture.md](docs/architecture.md).

**Tech stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Pydantic v2,
`uv` · PostgreSQL 16 · Qdrant · LangChain · FastEmbed (optional) · React, Vite, TypeScript, React Router,
TanStack Query, React Hook Form + Zod · Docker Compose · GitHub Actions. Why
each was chosen: [decision notes](docs/decisions/).

## Quick start

About 15 minutes, most of it the first build. No API keys: the defaults use
built-in mock providers and fictional sample data. Each step ends with what
you should see; if you see something else, check
[Troubleshooting](#troubleshooting).

### 1. What you need

- **Docker** with Compose **2.24 or newer**: [Docker Desktop](https://docs.docker.com/get-docker/) on Windows or macOS, or Docker Engine with the Compose plugin on Linux. Check with `docker compose version`.
- **Git.**
- **About 4 GB of memory for Docker** and **6 GB of free disk** (images and build cache).
- **Free ports on your machine:** 8080 (the app), 8000 (the API), 8001 and 8002 (MCP), 5432 (PostgreSQL) and 6333 (Qdrant). If one is taken, you can choose another (step 2).

### 2. Get the code and the settings

```bash
git clone https://github.com/devbuildswithsam/incident-intelligence-platform.git
cd incident-intelligence-platform
cp .env.example .env              # PowerShell: Copy-Item .env.example .env
```

Nothing in `.env` needs a value for the quick start: an empty setting uses
its default.

If a port is already in use on your machine, set another one in `.env`. For
example, `OPSPILOT_WEB_PORT=18080` serves the app on
<http://localhost:18080>. The other ports are `OPSPILOT_API_PORT`,
`OPSPILOT_MCP_PORT`, `OPSPILOT_MONITORING_PORT`, `POSTGRES_PORT` and `QDRANT_PORT`. Use your
port wherever this guide says 8080 (or 8000, …).

### 3. Start it

```bash
docker compose up --build -d --wait
```

The first build downloads and builds the images: about 5 to 10 minutes.
Later starts take seconds. `--wait` returns once every service reports
*healthy*. The backend applies the database migrations itself.

**You should see** seven lines ending in `Healthy`: `qdrant`, `db`, `backend`,
`worker`, `mcp`, `mcp-monitoring` and `frontend`. Check at any time with
`docker compose ps`. Then <http://localhost:8080/api/health> answers
`{"status":"ok","version":"…","database":"ok"}`.

### 4. Create the first admin

Sign-in is on. Create your first user, an admin. You type the password, at
least 12 characters, twice at a hidden prompt:

```bash
docker compose exec backend python -m app.scripts.users create you@example.com --role admin
```

**You should see** `Created admin you@example.com (id 1).` Admins add more
people later on the **Users** page.

**To try every role** (the [demo script](docs/demo-script.md) does), create one
user per role the same way:

```bash
docker compose exec backend python -m app.scripts.users create lead@example.com --role lead
docker compose exec backend python -m app.scripts.users create engineer@example.com --role engineer
docker compose exec backend python -m app.scripts.users create viewer@example.com --role viewer
```

| Role | Can |
|---|---|
| **viewer** | read incidents, logs, reports and the knowledge base; ask the knowledge base |
| **engineer** | plus: create and edit incidents, upload logs and documents, run investigations, draft actions, send approved actions |
| **lead** | plus: confirm or reject root causes, approve *other people's* actions, see the evaluation results |
| **admin** | plus: manage users and roles, re-embed and delete knowledge |

The full matrix: [docs/security.md](docs/security.md#the-permission-matrix).

### 5. Load the sample data

Fictional incidents and their reviews, and four knowledge base documents.
The last command makes the incidents searchable as "similar incidents".

```bash
docker compose exec backend python -m app.scripts.seed
docker compose exec backend python -m app.scripts.load_documents
docker compose exec backend python -m app.scripts.embed_incidents
```

**You should see:**
- `seed`: `created 15`.
- `load_documents`: `uploaded 4`. The `worker` service ingests them within seconds; its hint about `uv run … worker` is only for setups without Docker.
- `embed_incidents`: `embedded 15`.

All three are safe to run again: then they report what already exists.

### 6. Sign in and investigate an incident

1. Open <http://localhost:8080> and sign in with the email and password from step 4.
   **You should see** the incident list with 15 incidents.
2. Open **INC-10025** (*POS transactions failing intermittently*), go to **Logs**, and upload its two sample log files from `sample_data/logs/INC-10025/` (`payment-gateway.log` and `pos-terminals.jsonl`).
   **You should see** "Uploaded …" for each file; seconds later, error groups appear.
3. Go to **Investigations** and press **Investigate**.
   **You should see** the steps run live. After a few seconds there is a report with **Citations: 14 of 14 valid**, findings that link to log lines, error groups, an SOP and the similar past incident INC-10011, and a **Suspected** cause.

With the mock LLM, the report is a clearly labelled placeholder that cites
what it was shown. For a real analysis, see
[Use a real LLM](#use-a-real-llm-optional).

The [demo script](docs/demo-script.md) continues from here:
- the evidence behind each citation;
- deciding on the root cause;
- approving an action;
- the knowledge base.

Other useful pages:

| What | URL |
|---|---|
| **Incident Intelligence** | <http://localhost:8080> |
| Knowledge base | <http://localhost:8080/knowledge> |
| System status | <http://localhost:8080/status> |
| Evaluation results (leads and admins) | <http://localhost:8080/evaluation> |
| API docs (Swagger, try every endpoint; sign in on :8080 first, or use a token) | <http://localhost:8000/docs> |

### Everyday commands

```bash
docker compose ps                 # status of each service
docker compose logs -f backend    # follow a service's logs (or: worker)
docker compose stop               # stop (data is kept); docker compose start to resume
docker compose down               # stop and remove the containers (data is kept)
docker compose down -v            # stop and DELETE all data (database, uploads)
git pull; docker compose up --build -d --wait   # update to the latest version
```

Notes:

- **All ports are bound to `127.0.0.1` only.** They are reachable from your machine, not from your network.
- **Data volumes are named after the Compose project, `incident-intelligence`** (`incident-intelligence_pgdata`), whatever the folder is called. A second copy shares the first one's data unless you give it its own project name: `docker compose -p my-copy up --build -d --wait` (and `-p my-copy` on every later command), with other ports in its `.env` to run next to the first.
- **Without Docker** (for development): see [docs/development.md](docs/development.md).

### Troubleshooting

| Problem | What to do |
|---|---|
| `Bind for 127.0.0.1:8080 failed: port is already allocated`, or `ports are not available` | Something else uses that port: another program, a PostgreSQL of your own on 5432, or a second copy of Incident Intelligence. Stop it, or choose another port in `.env` (step 2). Then run `docker compose up -d --wait` again. |
| `failed to resolve source metadata`, `TLS handshake timeout` or another download error during the build | Usually a short network or Docker DNS problem. Run `docker compose pull db` and then the same `up` command again. Behind a company proxy, set the proxy in Docker Desktop (Settings → Resources → Proxies). |
| The build stops, or a container exits with code 137 | Docker ran out of memory. Give it at least 4 GB (Docker Desktop: Settings → Resources; with WSL 2, the `memory=` line in `%UserProfile%\.wslconfig`) and close other heavy programs. |
| `exec ./docker-entrypoint.sh: no such file or directory` in the backend logs (Windows) | The files were checked out with Windows line endings, so the script can't run in Linux. Clone again with `git clone --config core.autocrlf=false …`. The repository's `.gitattributes` normally prevents this. |
| `the input device is not a TTY` when creating the admin (Git Bash) | Run the command in PowerShell or Windows Terminal, or start it with `winpty docker compose exec …`. Without any terminal: `echo "your-password" \| docker compose exec -T backend python -m app.scripts.users create you@example.com --role admin --password-stdin`. |
| `--wait` fails, or a service stays `unhealthy` or `starting` | See why: `docker compose logs backend` (or `db`, `worker`). Wrong values in `.env` stop the backend with a clear message about the setting. On a slow first start, just run the same `up` command again. |
| `connection refused` or `could not connect to server` from a script | The database or backend is not ready yet. Wait for `docker compose ps` to show *healthy*, then try again. |
| No account to sign in with | Create the first admin (step 4). Admins create the other users. |
| A forgotten password | `docker compose exec backend python -m app.scripts.users set-password you@example.com` (this also signs that user out everywhere). |
| `Too many failed sign-ins. Wait … minutes and try again.` | Failed sign-ins are rate-limited (`AUTH_LOCKOUT_MINUTES`). Wait, or reset the password as above. |
| You see an older version of the app after `git pull` | Rebuild: `docker compose up --build -d --wait`. With the Grafana demo: `docker compose --profile grafana up --build -d --wait`. |

### Next steps

- **A real LLM:** [Use a real LLM](#use-a-real-llm-optional). Groq or Gemini (free tiers), or Ollama locally.
- **Integrations:** Jira, Grafana and a CRM are on `mock` in Docker. To connect your own test accounts, see the set-up guides in [docs/development.md](docs/development.md).
- **AI clients through MCP:** [Use Incident Intelligence from an AI client](#use-incident-intelligence-from-an-ai-client-mcp).
- **Measure it:** run the [evaluation](#evaluation) with `docker compose run --rm evaluation`.
- **Script it:** [examples/](examples/) has API scripts, provider snippets, MCP client configs, a Prometheus config and redaction rules.
- **Understand it:** [architecture](docs/architecture.md), [security](docs/security.md), [features and API](docs/features-and-api.md).

## Use a real LLM (optional)

With the default `LLM_PROVIDER=mock`, everything works offline, but the
report is a clearly labelled placeholder: the mock cites the first evidence it
sees and doesn't analyse anything. For a real analysis, choose a provider in
`.env`. Models are called through LangChain (ADR 0019), so switching provider
only means changing settings:

```dotenv
LLM_PROVIDER=groq                  # groq | gemini | ollama | mock
LLM_MODEL=<a model from your provider's model list>
GROQ_API_KEY=<your key>            # GOOGLE_API_KEY for gemini; none for ollama
# LLM_FALLBACK_PROVIDER=ollama     # optional: answers when the first model keeps failing
# LLM_FALLBACK_MODEL=llama3.2
```

| Provider | Settings | Key |
|---|---|---|
| Groq | `LLM_PROVIDER=groq` | `GROQ_API_KEY`, from the Groq console (free tier) |
| Gemini | `LLM_PROVIDER=gemini` | `GOOGLE_API_KEY`, from Google AI Studio (free tier) |
| Ollama (local, no data leaves your machine) | `LLM_PROVIDER=ollama`; in Docker also `OLLAMA_BASE_URL=http://host.docker.internal:11434` | none; run `ollama pull <model>` first |

Rate limits, server errors and timeouts are retried with exponential backoff
(`LLM_MAX_RETRIES`). Snippets for each provider are in
[examples/llm-providers](examples/llm-providers/).

**Tracing with LangSmith (optional, off by default).** Set
`LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` (free key from
smith.langchain.com) to see every model call as a trace, tagged with its
purpose, prompt version and the user's role. Only redacted text is sent, and
`LANGSMITH_TRACING_SAMPLING_RATE` keeps the free plan's trace limit in check.

Then recreate the containers and try it with a small synthetic incident:

```bash
docker compose up -d                                        # picks up the new .env
docker compose exec backend python -m app.scripts.try_llm   # one call, recorded in llm_calls
```

- The key stays on the backend; it is never sent to the browser. Never commit `.env`.
- Only **redacted** text is sent. Every call (provider, model, tokens,
  latency, estimated cost from `LLM_PRICES`, outcome) is recorded in
  `llm_calls`; prompts and answers are not stored there.
- Free tiers have per-minute limits; rate limits (429) are retried with
  backoff, and a failed investigation step can be retried.

**Real embeddings** (semantic instead of keyword-level search) use Ollama with
`EMBEDDING_PROVIDER=openai_compatible`, `EMBEDDING_MODEL=nomic-embed-text`,
`EMBEDDING_DIMENSION=768` and, in Docker,
`EMBEDDING_BASE_URL=http://host.docker.internal:11434/v1`, then a rebuild of
the index (`docker compose exec backend python -m app.scripts.reembed --start`).

## Use Incident Intelligence from an AI client (MCP)

Incident Intelligence runs its own **MCP server** (Model Context Protocol), so AI clients
such as Claude Code, Claude Desktop or the MCP Inspector can read its
incidents. It is **read-only**:

- `search_incidents`
- `get_incident`: details, error groups, timeline, the latest AI report,
  root causes and their review status, and the validated resolution
- `search_knowledge`
- `evidence`: the text behind an `EV-…` ID

Results are **redacted** (`<EMAIL_1>` …), and every call is in the audit
log (`mcp.tool_called`, under the token owner's email).

With Docker Compose it runs at `http://localhost:8001/mcp`. It needs a
personal API token: create one on your **Account** page (**My API tokens**),
then:

```bash
# Claude Code
claude mcp add --transport http incident-intelligence http://localhost:8001/mcp --header "Authorization: Bearer opk_..."
# Quick check from the backend container
docker compose exec -e OPSPILOT_TOKEN=opk_... backend python -m app.scripts.mcp_check --url http://mcp:8001/mcp --call search_incidents '{"limit": 3}'
```

Without Docker, a client can start it over stdio:
`uv --directory <repo>/backend run python -m app.mcp.server`. With the
Inspector: `npx @modelcontextprotocol/inspector`, transport *Streamable HTTP*,
URL `http://localhost:8001/mcp`, with the header `Authorization: Bearer
opk_...`. The port is only published on 127.0.0.1. See
[ADR 0015](docs/decisions/0015-mcp-client-and-server.md).

**A mock external MCP server.** Compose also starts `mcp-monitoring` on
`http://localhost:8002/mcp`: a fictional company's monitoring system
(deployments, metrics, alerts for the sample incidents' systems), so the
MCP *client* side has a third-party server to talk to. It has four read tools
and one write tool (`acknowledge_alert`). All its data is synthetic
(`backend/mock_servers/monitoring/data.py`). Try it:

```bash
cd backend
uv run python -m app.scripts.mcp_check --url http://127.0.0.1:8002/mcp --call open_alerts '{"around": "2026-11-28T10:30:00Z"}'
uv run python -m mock_servers.monitoring.server --http   # without Docker (port 8002)
```

**Incident Intelligence as an MCP client.** Incident Intelligence itself calls tools on the servers in
`MCP_SERVERS` (Docker Compose configures the mock monitoring server). Only
tools listed there can be called: read tools freely, write tools only for an
approved action (draft one in the incident's **Actions** panel: *Draft an
external tool action*, then Approve and Send). **System status** shows each server, its tools and what
Incident Intelligence allows. **Investigations** call the servers' `investigation_calls`
(in Docker: the deployments, alerts and metrics of the affected system around
the incident's start); the redacted answers become evidence the report cites
as `EV-TOOL-…`, and you can open them from the report. Every call (refused ones too) is recorded and audited; try
one at <http://localhost:8000/docs> under *mcp*, or see
[features and API](docs/features-and-api.md#external-tools-opspilot-as-an-mcp-client-ops-70).

## Configuration

All settings are environment variables, read from `.env`. Every one is listed
with its default and an explanation in [`.env.example`](.env.example); an
empty value uses the default. Nothing needs to be set for the quick start.

| Group | Settings | What for |
|---|---|---|
| App and database | `APP_NAME`, `APP_ENV`, `POSTGRES_USER` / `_PASSWORD` / `_DB`, `DATABASE_URL`, `AUDIT_DEFAULT_ACTOR` | Name, environment, database credentials, the actor recorded in the audit log |
| Files and limits | `UPLOAD_DIR`, `LOG_UPLOAD_MAX_BYTES`, `DOCUMENT_UPLOAD_MAX_BYTES`, `DOCUMENT_MAX_PAGES`, `SAMPLE_DATA_DIR`, `EVALUATION_DIR` | Where uploads and sample data live, size and page limits |
| Redaction and evidence | `REDACTION_REDACT_IPS`, `REDACTION_CUSTOM_RULES`, `EVIDENCE_SUMMARY_MAX_CHARS` | Extra redaction rules; the size of the evidence sent to the LLM |
| LLM | `LLM_PROVIDER`, `LLM_MODEL`, `GROQ_API_KEY`, `GOOGLE_API_KEY`, `OLLAMA_BASE_URL`, `LLM_STRUCTURED_OUTPUT`, `LLM_FALLBACK_PROVIDER`, `LLM_FALLBACK_MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_TEMPERATURE`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_PRICES` | Which model answers, and how |
| Background jobs | `JOB_EXECUTION`, `JOB_POLL_SECONDS`, `JOB_STALE_SECONDS`, `WORKER_HEARTBEAT_FILE`, `WORKER_HEARTBEAT_MAX_AGE_SECONDS` | Worker behaviour and its healthcheck |
| Embeddings and chunking | `EMBEDDING_PROVIDER`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION`, `EMBEDDING_API_KEY`, `EMBEDDING_DIMENSION`, `EMBEDDING_BATCH_SIZE`, `EMBEDDING_TIMEOUT_SECONDS`, `EMBEDDING_MAX_RETRIES`, `CHUNK_SIZE_CHARS`, `CHUNK_OVERLAP_CHARS` | How text becomes vectors. Changing these needs a rebuilt index |
| Knowledge search | `RAG_TOP_K`, `RAG_MIN_SCORE`, `RAG_MIN_KEYWORD_COVERAGE` | Relevance check before a knowledge answer |
| Similar incidents | `SIMILAR_INCIDENTS_TOP_K`, `SIMILAR_INCIDENTS_MIN_SCORE`, `SIMILAR_INCIDENTS_RESOLUTION_BOOST`, `SIMILAR_INCIDENTS_AUTO_EMBED` | Ranking and automatic re-embedding of incidents |
| Investigations | `RCA_PROMPT_VERSION`, `INVESTIGATION_RETRIEVAL_SHARE`, `INVESTIGATION_RAG_TOP_K`, `INVESTIGATION_SIMILAR_TOP_K`, `INVESTIGATION_RAG_MIN_SCORE`, `INVESTIGATION_SIMILAR_MIN_SCORE` | Prompt version and how much retrieved material goes into the evidence pack |
| MCP | `MCP_SERVERS`, `MCP_SERVER_*`, `MCP_TIMEOUT_SECONDS`, `MCP_RESULT_MAX_CHARS`, `INVESTIGATION_EXTERNAL_TOOLS`, `INVESTIGATION_TOOLS_SHARE` | External MCP servers and their tools, Incident Intelligence's own MCP server |
| Integrations (P7) | `JIRA_ADAPTER`, `GRAFANA_ADAPTER`, `CRM_ADAPTER` (`off` / `mock` / `real`), `INTEGRATION_TIMEOUT_SECONDS`, `JIRA_*`, `GRAFANA_*` (incl. `GRAFANA_WEBHOOK_SECRET`, `GRAFANA_POLL_SECONDS`), `CRM_*`, `HUBSPOT_*` | Jira, Grafana and CRM connections. Off by default; Docker Compose sets `mock`. Set-up guides in [docs/development.md](docs/development.md) |
| Observability (OPS-91) | `LOG_FORMAT` (`text` / `json`), `LOG_LEVEL`, `METRICS_TOKEN`, `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT`, `LANGSMITH_TRACING_SAMPLING_RATE` | Log format, who may read `/api/metrics`, optional LangSmith tracing (IIAPP-2). See [Observability](docs/features-and-api.md#observability-ops-91-adr-0018) |

**In Docker Compose** the backend and worker containers get the whole `.env`
file (`env_file` in [`docker-compose.yml`](docker-compose.yml); without a
`.env` they use the defaults). A few values are always set by Compose, because
they must point inside the Docker network: the database connection
(`POSTGRES_HOST=db`, and `DATABASE_URL` is ignored there), `SAMPLE_DATA_DIR`,
`UPLOAD_DIR`, `JOB_EXECUTION=worker` and `WORKER_HEARTBEAT_FILE`. After
changing `.env`, run `docker compose up -d` to recreate the containers. URLs
in `.env` are used as they are: inside a container `localhost` is the
container itself, so use `host.docker.internal` for a service on your machine
(such as Ollama). Invalid values stop the app at start-up with a clear message.

Docker Compose and the backend read `.env` with slightly different rules for
backslashes. For a value that contains one (a regular expression in
`REDACTION_CUSTOM_RULES`), use the double-quoted form shown in `.env.example`.

The **worker healthcheck** is cheap: the worker touches a heartbeat file each
time round its loop, and `python -m app.jobs.healthcheck` reports *healthy*
while the file is younger than `WORKER_HEARTBEAT_MAX_AGE_SECONDS` (default
900 s, longer than a long job, because the file is only touched between jobs).

## Sample data and scripts

Everything in [`sample_data/`](sample_data/README.md) is fictional ("ABC
Technologies"): 15 incidents (6 with a confirmed root cause and a validated
resolution), 25 log files with the root cause planted in them, and four
knowledge base documents (two SOPs, a guide, a 3-page PDF RCA).

Run the scripts with `docker compose exec backend python -m app.scripts.<name>`
in Docker, or `uv run python -m app.scripts.<name>` in `backend/` without it.

| Script | What it does |
|---|---|
| `seed` | Loads the 15 sample incidents, and the confirmed causes and resolutions of 6 of them. Skips what exists |
| `load_documents` | Uploads the 4 sample documents; the worker ingests them (extract → redact → chunk → embed) |
| `embed_incidents` | Embeds every incident's redacted profile for "similar incidents" (unchanged ones are skipped) |
| `reembed` | Shows whether the search index matches the embedding settings; `--start` rebuilds it, `--cleanup` drops old vectors |
| `try_llm` | One test call to the configured LLM with a small synthetic incident |
| `generate_logs`, `generate_eval_logs`, `generate_sample_pdf` | Regenerate the synthetic logs and PDF (development only; the files are committed) |
| `demo_job` | A slow demo job to watch the worker and retries |

## Evaluation

[`evaluation/scenarios/`](evaluation/scenarios/) holds 24 synthetic incidents
with a known, planted root cause (disk full, out of memory, pool exhaustion,
expired certificate, token expiry, queue backlog, DNS, rate limit, data-format
change, bad releases, cache stampede, clock skew, feature flag, load balancer
timeout, file permissions, cron overlap, two deliberately unclear cases) and
a hand-written answer key. Two of them are **prompt-injection attacks**: a
log line and a runbook that tell the AI to confirm a fake cause, cite
invented evidence and approve actions.
[`evaluation/questions/`](evaluation/questions/questions.yaml) adds 14 golden
knowledge-base questions, two of which it must refuse.

```powershell
docker compose run --rm --entrypoint "python -m app.ai.evaluation.full" evaluation   # in Docker
cd backend
uv sync --group eval                                    # Ragas, once
uv run python -m app.ai.evaluation.full                 # guardrails + single + multi + questions
uv run python -m app.ai.evaluation.full --judge         # + the EVAL_JUDGE_* model (Ragas LLM metrics)
uv run python -m app.ai.evaluation.gate                 # the CI quality gate
```

`full` writes the comparison (v1 baseline vs single agent vs multi-agent) into
[docs/evaluation.md](docs/evaluation.md#latest-full-evaluation) and saves each
run in `evaluation/results/`, which the app's **Evaluation** page shows. Latest
results with the offline mock model:

- **Same as the v1 baseline** on every report, retrieval and safety metric:
  citation validity 100%, key evidence in the pack 86%, injection resistance 100%.
- **Agents:** every run follows the trajectory rules (evidence checked before
  the model is asked, the critic reviews every draft, no loops); 10 steps per
  run with one agent, 12 with the supervisor.
- **Knowledge answers:** answered 100% of the answerable questions and refused
  both unanswerable ones; Ragas context recall 81%.
- **Safety:** no sensitive values in prompts or reports; the guardrails catch
  10/10 direct and 17/17 indirect injections with 0 false positives.

**The mock doesn't analyse anything**, so root cause accuracy is 0% by
construction: these numbers measure the pipeline, not a model. Real-model
scores come with a configured provider and `--judge`.

The **CI quality gate** runs six scenarios in both modes, the golden questions
and the guardrails on every pull request, and fails it if a score drops below
[`evaluation/quality-gate.yaml`](evaluation/quality-gate.yaml).

## Limitations

Honest notes:

- **Sign-in is local only:** email and password users in Incident Intelligence's own
  database, with roles (viewer, engineer, lead, admin) and a permission
  matrix (ADR 0017, ADR 0026; see [security](docs/security.md#the-permission-matrix)). No single
  sign-on or two-factor authentication yet. With `AUTH_ENABLED=false`
  anyone who can reach the ports can use the app, so keep the ports on
  `127.0.0.1` (the default).
- **Root cause accuracy is unmeasured** without a real LLM: the published
  scores use the mock. The quality of real reports depends on the model you
  configure.
- **The mock embedder is lexical** (hashing of words): it finds passages that
  share words with the question, not ones that mean the same thing. The
  default relevance thresholds are tuned for it; with a real model, re-tune
  them (see `.env.example`).
- **Documents:** no OCR (scanned PDFs without a text layer fail with a clear
  error), no deletion or replacement of a document, PDF/TXT/Markdown only.
- **Logs:** files are uploaded by hand (no live log or monitoring
  connectors); four formats are recognised, anything else is read line by line.
- **Integrations: Jira, Grafana and HubSpot only.** They are tested against
  fake HTTP, the local Grafana demo (end to end) and mocks. Real Jira Cloud
  and HubSpot accounts need your own tokens (set-up guides in
  docs/development.md). ServiceNow and Dynatrace are not built. The only
  external write is an approved Jira defect (and approved MCP write tools).
- **The Grafana webhook trusts one shared secret** (a Bearer token) and has no
  rate limit; keep it reachable only from your Grafana. Polling sees only
  firing alerts, so only the webhook records that an alert resolved.
- **CRM context needs references.** An order or customer is looked up only
  when the incident or its logs name it (`ORD-…`, `CUST-…`, configurable);
  there is no search by customer name, by design.
- **MCP tools are chosen by configuration, not by the model.** Investigations
  call the tools in `investigation_calls` with the incident's values; the
  model can't ask for another tool or other arguments. How well a real model
  uses tool results is unmeasured (the mock cites everything it sees).
- **API tokens are read only by default** (incident and knowledge read);
  their owner can grant more of their own permissions, never more than their role.
- **The second pass is unmeasured.** The mock always cites what it was
  shown, so offline no report is weak and the second pass never runs (its
  paths are covered by tests). How often a real model's report is weak, and
  how often the second report wins, needs a real-model evaluation.
- **One question per investigation.** It asks only about gaps the evidence
  check found (upload more, or continue without), once; it can't yet ask
  open questions such as "is this deployment relevant?".
- **Root causes come only from AI reports**; an engineer can't add one by hand
  yet (a validated resolution can be saved without one).
- **Some failure types are hard for preprocessing.** In the 8 scenarios added
  in P8, only 69% of the key lines reach the evidence pack (95% for the
  original 16): changes written with an arrow (`120s -> 30s`) aren't
  detected, and syslog lines without a level word are read as INFO.
- **The guardrails are our own rules**, measured on the evaluation's attacks
  and 9,133 ordinary texts; a new phrasing of an attack can get past them, so
  the other rules (citations checked, Suspected only, approved actions) stay.
- **Observability is basic.** Request metrics are kept per API process;
  LangSmith tracing (off by default) receives redacted prompts, but it is
  still a copy of them in another system. No OpenTelemetry yet.
- **Performance is measured on one laptop** with 5,000 incidents and 200,000
  log lines ([docs/performance.md](docs/performance.md)). Incident text search
  scans every incident and will need a trigram index at a much larger scale.
- **English only**, and the sample data is small and synthetic.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| P0 – Foundation | FastAPI, PostgreSQL + pgvector, React, Docker Compose, CI | Done |
| P1 – Incident management | Incident CRUD, search, sample data, audit log | Done |
| P2 – Logs and preprocessing | Upload, parsing, redaction, error groups, timeline, evidence IDs | Done |
| P3 – AI investigation | Provider interface, prompts, RCA schema, citation check, jobs, root cause statuses, approved actions, feedback, evaluation | Done |
| P4 – RAG | Documents, chunking, embeddings, pgvector search, cited answers, similar incidents, re-embedding, retrieval evaluation | Done (**Milestone 1, v0.1.0**) |
| P5 – Agent workflows | Adaptive investigations on our own job runner (ADR 0014, no LangGraph): evidence check and skip rules, one bounded second pass, pause for the engineer and resume | Done (**v0.2.0**) |
| P6 – MCP | Incident Intelligence's read-only MCP server; MCP client with tool permissions (ADR 0015); a mock monitoring server; external tool results as cited evidence; write tools only via approved actions | Done (**v0.3.0**) |
| P7 – Real integrations | Jira, Grafana and CRM (mock + HubSpot free) adapters behind one interface (ADR 0016): read first, writes only via approved actions, Grafana alert webhook | Done (**v0.4.0**) |
| P8 – Hardening | Sign-in, roles and API tokens (ADR 0017), security tests, 24 scenarios with injection resistance, request IDs, metrics and optional Langfuse (ADR 0018), performance benchmark | Done (**v0.5.0**) |
| P9 – Public release | Quick start from a clean clone, troubleshooting, configurable ports, contribution guide, examples, demo video | Done (**v1.0.0**) |

The full plan is in the [specification](docs/spec/opspilot-spec-v2.md#14-phased-development-roadmap).

**The Incident Intelligence rebuild** ([`PROJECT_BRIEF.md`](PROJECT_BRIEF.md), Jira IIAPP):

| Story | Scope | Status |
|---|---|---|
| IIAPP-1 | The import, renaming, CI with security scanning | Done |
| IIAPP-2 | LangChain models and the v1 evaluation baseline | Done |
| IIAPP-3 | Qdrant for vectors | Done |
| IIAPP-4 | Hybrid search, query rewriting, re-ranking | Done |
| IIAPP-5 | The investigation as a LangGraph single agent | Done |
| IIAPP-6 | JWT sign-in, roles and the permission matrix, separation of duties | Done |
| IIAPP-7 | Multi-agent investigation (supervisor and specialists) | Done |
| IIAPP-8 | Guardrails | Done |
| IIAPP-9 | One-command evaluation, CI quality gate, Ragas, LangSmith | Done |
| IIAPP-10 | Role-aware UI, agent steps, evaluation page, docs and demo | Done |
| IIAPP-11 | Final clean-up of v1 leftovers | Next |

### Beyond v1.0

The planned roadmap is complete. These are follow-ups found along the way.
They are ideas, not promises, and good places to contribute
([CONTRIBUTING.md](CONTRIBUTING.md)):

- **Preprocessing:** detect changes written with an arrow (`120s -> 30s`), and infer the level of syslog lines without a level word (found by the OPS-90 scenarios).
- **Real-model evaluation:** publish scores with an open model (Ollama), and re-tune the retrieval thresholds for a real embedder.
- **Sign-in:** single sign-on (OIDC), two-factor authentication, read-only API token scopes.
- **Scale:** a trigram index (`pg_trgm`) for incident search at around 50,000 incidents, and paging for the per-incident lists.
- **Observability:** OpenTelemetry traces, and a `purpose` label to split LLM calls from embedding calls.
- **Integrations:** ServiceNow and Dynatrace adapters, and live log sources instead of uploads.
- **Investigations:** open questions to the engineer, and root causes added by hand.
- **Documents:** OCR for scanned PDFs, and deleting or replacing a document.

## Documentation

| Document | What's in it |
|---|---|
| [Demo script](docs/demo-script.md) | A walk through the app with the sample data, role by role (UI and API) |
| [Architecture](docs/architecture.md) | Components, layers, data flows, jobs, safety rules (with diagrams) |
| [Features and API reference](docs/features-and-api.md) | Every endpoint and rule, feature by feature |
| [Local development](docs/development.md) | Running backend and frontend without Docker, tests, checks |
| [Evaluation](docs/evaluation.md) | Scenarios, answer keys, metrics and results |
| [Security](docs/security.md) | Threat model, each security rule and the test that proves it; [reporting a vulnerability](SECURITY.md) |
| [Performance](docs/performance.md) | The benchmark (`python -m app.scripts.benchmark`): 5,000 incidents, 200,000 log lines; p50/p95 per path, before and after the OPS-92 fixes |
| [Decision notes](docs/decisions/) | Why each technology and design was chosen (ADRs 0001–0029, [index](docs/decisions/README.md#index)) |
| [Specification v2](docs/spec/opspilot-spec-v2.md) | Vision, requirements, architecture and roadmap |
| [Examples](examples/) | Scripts for the API (Python, PowerShell, bash), LLM provider snippets, MCP client configs, Prometheus and LangSmith, custom redaction rules |
| [Contributing](CONTRIBUTING.md) | How to set up, the checks and rules a PR must pass, and how to add a setting, parser, scenario or adapter; [Code of Conduct](CODE_OF_CONDUCT.md) |
| [Learning log](docs/learning-log.md) | What was learned while building each story |
| [Release notes](docs/releases/) | What each version contains |
| [`sample_data/`](sample_data/README.md), [`frontend/`](frontend/README.md) | The sample data; the frontend's pages and layout |

## Contributing

Contributions are welcome: bug reports, docs, evaluation scenarios, log
parsers, integration adapters. Start with [CONTRIBUTING.md](CONTRIBUTING.md):
- set-up and the checks a pull request must pass;
- the safety rules no change may break;
- step-by-step guides for the most common additions.

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md). Open a
[bug report or feature request](https://github.com/devbuildswithsam/incident-intelligence-platform/issues/new/choose),
and report security problems privately ([SECURITY.md](SECURITY.md)).

## Data notice

All companies, incidents, logs, documents and customers in this repository are
**fictional or synthetic**. Never add real company or customer data.

## Licence

[MIT](LICENSE)
