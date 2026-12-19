# Features and API reference

The detailed reference for every Incident Intelligence feature, story by story: the API
endpoints, the rules behind them and how to try each one. For a first look,
start with the [README](../README.md) and the [demo script](demo-script.md);
for how the pieces fit together, see the [architecture](architecture.md).

The examples use the local development ports (API on `127.0.0.1:8000`). In
Docker Compose the same API is also reachable through the frontend at
`http://localhost:8080/api/...`, and the scripts run with
`docker compose exec backend python -m app.scripts.<name>` instead of
`uv run python -m app.scripts.<name>`.

All examples use fictional, synthetic data.

## Users and sign-in (OPS-85, ADR 0017; IIAPP-6, ADR 0026)

Sign-in is on by default (`AUTH_ENABLED=true`, from OPS-87): every `/api`
route needs a signed-in user, except `GET /api/health`, the three sign-in
routes below and the Grafana webhook (which checks its own secret). Anything
else answers **401 Sign in first.** With `AUTH_ENABLED=false` the API is open
to anyone who can reach it, as before P8.

**In the browser (OPS-87):** every page sends you to **/login** until you
sign in, then back to the page you wanted. Your name and role are in the top
bar; the name opens **Account** (change your password), and **Sign out** ends
the session. Buttons your role can't use are hidden (a viewer sees a
"read-only access" note); the API refuses them anyway. Admins also get the
**Users** page. On a fresh install, the sign-in page explains how to create
the first admin.

| Method and path | What it does |
|---|---|
| `POST /api/auth/login` `{"email", "password"}` | Checks the password and sets two HttpOnly, SameSite=Strict cookies: `ii_access`, a JWT access token valid `AUTH_ACCESS_MINUTES` (15) for path `/api`, and `ii_refresh`, a refresh token valid `AUTH_SESSION_HOURS` for path `/api/auth`. Failures are audited (`user.sign_in_failed`). Wrong email or password: **401**, the same message for both. After `AUTH_MAX_FAILED_LOGINS` failures for one email or client: **429** for `AUTH_LOCKOUT_MINUTES` |
| `POST /api/auth/refresh` | Needs `X-Requested-With`. Swaps the refresh cookie for a new access and refresh token (each refresh token works once). A refresh token used twice ends that sign-in (401, audited as `user.refresh_token_reused`). The UI calls it by itself when the API answers 401 |
| `POST /api/auth/logout` | Ends the sign-in (204): the refresh token and every access token from it stop working at once |
| `GET /api/auth/me` | `{"auth_enabled", "user": {"id", "email", "display_name", "role"} or null, "needs_first_admin"}`. `needs_first_admin` is true while sign-in is on and no user exists yet |

Rules:

- **Writes need `X-Requested-With`** (any value) when you use the cookie:
  `POST`, `PUT`, `PATCH` and `DELETE` without it get **403**. This stops
  other websites from making changes with your cookie (CSRF).
- **The audit log names the signed-in user** (their email). A background job
  remembers who queued it (`jobs.requested_by`), and its events name that
  person too.
- A sign-in lasts `AUTH_SESSION_HOURS` (12); its access token is renewed
  every `AUTH_ACCESS_MINUTES` (15) with the refresh token. Only a SHA-256 hash
  of the refresh token is stored. Signing out, changing a password,
  deactivating a user or changing their role takes effect on the next
  request. Set `AUTH_JWT_SECRET` (at least 32 characters) in production.
- Passwords: at least 12 characters, stored as scrypt hashes.

### Roles and permissions (OPS-86, IIAPP-6)

Every user has one role: **viewer**, **engineer**, **lead** or **admin**.
Each role grants a set of permissions (the full matrix is in
[security](security.md#the-permission-matrix)):

| Role | May |
|---|---|
| **viewer** | read everything, search the knowledge base and ask it questions, manage their own password and tokens |
| **engineer** | plus: work incidents (incidents, logs, markers, feedback, resolutions), start and answer their own investigations, draft actions and send approved ones, upload documents, read from integrations and MCP servers |
| **lead** | plus: approve and reject actions, confirm or reject root causes, answer anyone's investigation, run evaluations |
| **admin** | plus: manage users, delete documents, rebuild the knowledge index |

Every route declares the permission it needs (`@requires(Permission.X)`, or
`@public`); a route without one is refused for everyone (**deny by
default**), and a test checks every route. Sensitive services check again,
so a background job (acting as the user who queued it), the MCP server or a
script can't go around the rule. A refusal answers **403** "You don't have
the permission incident:write (your role: viewer)." and is audited as
`permission.denied`.

**Separation of duties:** whoever drafted a pending action can't approve it
(403), whatever their role; another lead must. Only the person who drafted
an action, or a lead, may edit it; only the person who started an
investigation, or a lead, may answer its question.

### Managing users (admin)

| Method and path | What it does |
|---|---|
| `GET /api/users` | All users (never their password hashes) |
| `POST /api/users` `{"email", "password", "role", "display_name"?}` | Create one (201). 409 if the email exists, 422 if the password is too weak |
| `PATCH /api/users/{id}` `{"display_name"?, "role"?, "is_active"?}` | Change a user. Takes effect on their next request. Deactivating ends their sessions. 409 if it would leave no active admin |
| `POST /api/users/{id}/password` `{"password"}` | Set a new password (204); ends their sessions |
| `POST /api/auth/password` `{"current_password", "new_password"}` | Anyone: change your own password (204). All your sessions end, so sign in again |

Every change is audited (`user.created`, `user.updated` with the changed
fields, `user.password_changed`), never with a password or hash.

**Users** can also be managed with a script (the UI follows in OPS-87):

```bash
uv run python -m app.scripts.users create you@example.com --role admin   # asks for the password twice
uv run python -m app.scripts.users list
uv run python -m app.scripts.users set-password you@example.com          # ends their sessions
echo "$PASSWORD" | uv run python -m app.scripts.users create ci@example.com --password-stdin
```

Or set `FIRST_ADMIN_EMAIL` and `FIRST_ADMIN_PASSWORD` in `.env`: the
backend creates that admin at start-up if there are no users yet.

Try it with curl (cookie jar in `jar.txt`):

```bash
curl -c jar.txt -H 'Content-Type: application/json'   -d '{"email": "you@example.com", "password": "..."}' http://127.0.0.1:8000/api/auth/login
curl -b jar.txt http://127.0.0.1:8000/api/incidents
curl -b jar.txt -H 'X-Requested-With: curl' -H 'Content-Type: application/json'   -d '{"title": "Card payments failing", "priority": "P2", "affected_system": "POS"}'   http://127.0.0.1:8000/api/incidents
```

### Personal API tokens (OPS-88)

Scripts, CI and AI clients can't use the browser's cookie. They send a
personal API token instead: `Authorization: Bearer opk_...`.

- Create one on the **Account** page (**My API tokens**): give it a name and
  an expiry (30 days, 90 days, 1 year or never). **The token is shown once.**
  The database keeps only a SHA-256 hash and the first 8 characters
  (`opk_AbCd`), so you can tell your tokens apart.
- A token acts as its owner, with the owner's **current** role, limited to
  the token's **scopes** (IIAPP-6): permissions picked when it's created,
  read-only (`incident:read`, `knowledge:read`) unless you add more, and
  never more than your role has (422). The MCP server checks each tool
  against the scopes. The audit log names the owner. It needs no `X-Requested-With` header (there's no
  cookie to misuse).
- A revoked or expired token, or one whose owner was deactivated, gets
  **401** with `WWW-Authenticate: Bearer`. A token that is sent is the only
  credential looked at: a wrong token isn't rescued by a cookie.
- Tokens are managed only from a signed-in browser: a token can't list,
  create or revoke tokens (403), so a leaked token can't make itself a
  replacement. At most 20 active tokens per user.

| Method and path | What it does |
|---|---|
| `GET /api/auth/tokens` | Your tokens, newest first: `id`, `name`, `prefix`, `created_at`, `expires_at`, `last_used_at` (updated at most once a minute), `revoked_at`, `active`, `scopes` |
| `POST /api/auth/tokens` `{"name", "expires_in_days", "scopes"}` | Create one (`expires_in_days` 1–365, default 90; `null` for never; `scopes` a list of permissions, default read-only) → 201 with `token`, shown this once |
| `DELETE /api/auth/tokens/{id}` | Revoke one of yours; it stops working at once |

```bash
export INCIDENT_INTEL_TOKEN=opk_...          # PowerShell: $env:INCIDENT_INTEL_TOKEN = "opk_..."
curl -H "Authorization: Bearer $INCIDENT_INTEL_TOKEN" http://127.0.0.1:8080/api/incidents
```

## Incident API

Try every endpoint in the browser at <http://127.0.0.1:8000/docs> ("Try it out").

| Method and path | What it does |
|---|---|
| `POST /api/incidents` | Create an incident (starts as **New**, gets the next `INC-` code) → 201 |
| `GET /api/incidents` | List: `q` (search title, description, code), `status`, `priority`, `category`, `environment` (repeat a filter for "any of"), `page`, `page_size` (max 100), `sort` (e.g. `-created_at`, `priority`) |
| `GET /api/incidents/{id}` | One incident, or 404 |
| `PATCH /api/incidents/{id}` | Change only the fields sent. Resolved/Closed fills `resolved_at`; reopening clears it |
| `GET /api/incidents/{id}/audit` | The incident's history, oldest first: its own changes (created, updated, status_changed), its log files (uploaded, parsed, parse_failed) and its timeline markers (created, deleted; deleted markers are still listed) |

Errors: 404 → `{"detail": "Incident 99 not found"}`. 422 → `{"detail": [{"loc", "msg", "type", "input"}]}`,
the same shape for Pydantic validation and for business rules (e.g. `resolved_at` before `started_at`).
Times (`started_at`, `detected_at`, `resolved_at`) may not be more than 5 minutes in the future.

## Log files API

| Method and path | What it does |
|---|---|
| `POST /api/incidents/{id}/logs` | Upload one log file (multipart form field `file`) → 201 |
| `GET /api/incidents/{id}/logs` | The incident's log files (name, size, SHA-256, type, parse status, format, entry count), oldest first |
| `GET /api/incidents/{id}/logs/{log_id}/download` | The file exactly as uploaded, as a download |
| `GET /api/incidents/{id}/logs/{log_id}/entries` | One page of the file's parsed entries in line order, with `total`. Filters: `from`, `to` (ISO times; UTC if no zone), `level` (repeat for several), `service`, `host`, `q` (keyword in message or stack trace, any case). `limit` (default 100, max 500), `offset`. `at_line=47` returns the page with that line and sets `target_line_no` |
| `GET /api/incidents/{id}/logs/facets` | The services and hosts in the incident's logs, and their first/last timestamp (for filter menus) |

Try it with a sample log (incident 1 must exist):

```powershell
curl.exe -F "file=@sample_data/logs/INC-10025/payment-gateway.log" http://127.0.0.1:8000/api/incidents/1/logs
```

Only `.log`, `.txt`, `.json` and `.jsonl` files containing UTF-8 text are accepted, up to
`LOG_UPLOAD_MAX_BYTES` (default 20 MB). Rejections have clear messages:

| Problem | Status |
|---|---|
| Wrong extension | 415 |
| Too large | 413 |
| Empty, binary or not UTF-8 | 422 |
| Same content already uploaded to the incident | 409 |

Files are stored under generated names in `UPLOAD_DIR`
(default `uploads/`, git-ignored; a Docker volume in Compose), so a file name can never
choose where a file is written. See
[ADR 0007](decisions/0007-python-multipart-for-uploads.md).

After the upload, a background job (run by the worker) **parses** the file into
the `log_entries` table: one
row per log event, in the same shape for every format (timestamp, level, service,
host, logger, message, trace/request/transaction IDs, stack trace, other fields).
Each entry keeps its file and line numbers (`line_no` to `end_line_no`, which
covers a Java stack trace), so it can always be traced back to the original
lines. The format is detected from the first 50 lines:

| Format | Recognised by | Example |
|---|---|---|
| `jsonl` | one JSON object per line | `sample_data/logs/INC-10025/pos-terminals.jsonl` |
| `syslog` | `<ISO time> <host> <program>[pid]: ...` | `sample_data/logs/INC-10001/rpt-db-02-syslog.log` |
| `text` | `<time> <LEVEL> [thread] logger [context] - message` | `sample_data/logs/INC-10025/payment-gateway.log` |
| `raw` | anything else (one entry per line) | |

The upload answers at once with `"status": "uploaded"`. When the worker has
parsed the file, the file list shows `"status": "parsed"`, the `format` and the
`entry_count`; the Logs tab checks every second until then. If parsing fails,
the file is kept with `"status": "failed"` and a `parse_error`. Parsers live in `backend/app/preprocessing/parsers/`; to add a
format, subclass `LogParser` and register it in `detect.py`. The `raw` column
(the original text) stays in our database and is never sent to an LLM.

## Background jobs

Slow work runs as a **job**: a row in the `jobs` table with one `job_steps` row
per step. The worker (`python -m app.jobs.worker`) claims queued jobs with
`SELECT … FOR UPDATE SKIP LOCKED`, so several workers never take the same one.
It runs each step and records its progress.

| Endpoint | What it does |
|---|---|
| `GET /api/jobs/{id}` | Status, attempts, error and every step (status, start/finish, message). Poll it while the job runs |
| `GET /api/jobs?incident_id=&limit=` | Recent jobs, newest first |
| `POST /api/jobs/{id}/retry` | Queue a **failed** job again (202). It continues at the failed step; earlier steps keep their results. 409 if the job didn't fail |

- **Interrupted jobs:** when a worker starts, jobs left "running" with no progress for `JOB_STALE_SECONDS` (default 600) were interrupted by a crash or restart. They're marked failed, so they can be retried.
- **Try it:**
  - `uv run python -m app.scripts.demo_job --seconds 5 --fail-at work` queues a slow three-step job whose "work" step fails the first time.
  - Watch it with `GET /api/jobs/<id>`, then retry it.
- **Tests:** they run jobs **inline** (`JOB_EXECUTION=inline`, set in `tests/conftest.py`), so no worker is needed.

## Observability (OPS-91, ADR 0018)

**Request IDs.** Every API response has an `X-Request-ID` header. Send your
own (letters, digits, `.`, `_`, `-`; up to 64 characters) and Incident Intelligence keeps
it; otherwise it makes one. The ID is in every log line of that request, is
stored with the jobs the request queued (`request_id` in `GET /api/jobs/{id}`),
and the worker logs under the same ID. If the server crashes, the answer is:

```json
{"detail": "Internal server error. Quote this request ID when you report it.", "request_id": "3f9c2a1b7d0e4c55"}
```

Search the logs for that ID to find the error and its traceback.

**Logs.** One access line per request (`GET /api/incidents 200 12ms`).

| `LOG_FORMAT` | Looks like |
|---|---|
| `text` (default) | `2026-12-07 10:42:03,120 INFO [3f9c2a1b7d0e4c55] app.requests: GET /api/incidents 200 12ms` |
| `json` | `{"time": "2026-12-07T10:42:03.120+00:00", "level": "INFO", "logger": "app.requests", "request_id": "3f9c2a1b7d0e4c55", "message": "GET /api/incidents 200 12ms", "route": "/api/incidents", "status": 200, "duration_ms": 12}` |

**Metrics: `GET /api/metrics`** (Prometheus text format).

| Metric | What |
|---|---|
| `incident_intel_info{version}` | The running version |
| `incident_intel_http_requests_total{method,route,status}` | Requests, by route template (`/api/incidents/{incident_id}`; unknown paths are `unmatched`) |
| `incident_intel_http_request_duration_seconds` | Latency histogram, by method and route |
| `incident_intel_jobs{type,status}`, `incident_intel_job_queue_length` | Jobs in the database; jobs waiting for a worker |
| `incident_intel_llm_calls_total{provider,model,status}` | Model calls (API and worker): LLM calls and embedding calls, as recorded in `llm_calls` (an embedder shows up under its own model name, such as `mock-hash`) |
| `incident_intel_llm_tokens_total{…,kind}`, `incident_intel_llm_cost_usd_total` | Tokens in and out, estimated cost (`LLM_PRICES`) |
| `incident_intel_external_calls_total{transport,server,status}` | MCP and integration calls |

Request numbers are kept per API process (they restart at zero). Everything
else is counted in the database. No incident text or user data is in the
page.

Who may read it: anyone when `AUTH_ENABLED=false`; otherwise an admin
(browser or personal API token), or a scraper that sends `METRICS_TOKEN`:

```yaml
# prometheus.yml
scrape_configs:
  - job_name: incident-intelligence
    metrics_path: /api/metrics
    authorization:
      credentials: <your METRICS_TOKEN>
    static_configs:
      - targets: ["localhost:8000"]
```

**LLM tracing with LangSmith (optional, off by default; IIAPP-2, ADR 0021).**
Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` (and optionally
`LANGSMITH_PROJECT`, default `incident-intelligence`). Each model call then
appears as a trace named after its schema (`rca_report`, `kb_answer`,
`match_verdict`), tagged `purpose:…`, `prompt:…` and `role:…`, with the request
ID, prompt version, investigation and job in its metadata. The user's role is
sent, never their name or email. Only redacted text is sent (it is redacted
again on the way out). `LANGSMITH_TRACING_SAMPLING_RATE` (0-1) traces a share
of investigations, all of an investigation's calls or none. Our settings are
the only switch: a stray `LANGSMITH_TRACING` environment variable outside
`.env` changes nothing. If LangSmith is slow or down, the call carries on.

## Error groups

After each upload, and whenever the incident's start or resolve time changes (an
edit, resolving or reopening), the incident's errors are grouped again, so you see a
short list of distinct problems instead of thousands of lines:

```powershell
curl.exe http://127.0.0.1:8000/api/incidents/1/error-groups
```

- **Which entries:** WARN, ERROR and FATAL; entries without a level (syslog) only if
  they contain an error word ("failed", "timeout", "no space", ...).
- **Template:** the message with its variable parts masked, e.g.
  `Card transaction timed out after 30000 ms` -> `Card transaction timed out after <NUM> ms`.
  Same template + service + level = one group.
- **Per group:** `count`, `first_seen`, `last_seen`, up to 5 samples
  (`sample_entry_ids`, and `sample_evidence_ids` with their file and line, e.g.
  `EV-LOG-12:47`), `count_before` / `count_during` the incident, and `is_spike`.
- **Spike:** at least 3 occurrences during the incident (`started_at` to `resolved_at`,
  or the last log line if it's still open), and at least 3x more often than before it.
  An error never seen before counts as "once before", so rare background noise isn't
  flagged. Without a `started_at`, nothing is a spike.
- **Order (`rank`):** spikes first, then the most frequent. `?limit=` (default 50, max 500).

The rules are in `backend/app/preprocessing/templates.py` and `grouping.py`.

## Evidence: IDs, timeline and summary

Every fact the AI uses has an **evidence ID** an engineer can open:

| ID | Points to |
|---|---|
| `EV-LOG-12:47` | log file 12, the entry covering line 47 (a line inside a stack trace finds its entry) |
| `EV-GRP-7-3f2a9c01b4de` | incident 7's error group with that fingerprint (stable when groups are recomputed) |
| `EV-MRK-5` | timeline marker 5, a change an engineer added (see below) |
| `EV-INC-10011` | incident INC-10011, cited as a similar past incident (OPS-41; the lookup returns its `incident_id`) |

| Method and path | What it does |
|---|---|
| `GET /api/evidence/{id}` | The record behind an ID (422 if malformed, 404 if unknown) |
| `GET /api/incidents/{id}/timeline` | Incident times, markers engineers added, first occurrence of the top errors, spikes and when they stopped, changes found in the logs at any level (deployments, version starts, config reloads and setting changes, scaling, migrations and `DROP INDEX`, key and certificate rotation, jobs disabled...; the 20 nearest the incident start) |
| `GET /api/incidents/{id}/evidence-summary` | The compact pack an investigation sends to the LLM: incident, timeline, top error groups with sample lines, every fact with its ID |

The summary is **redacted** (one Redactor per pack, so `<EMAIL_1>` is the same person
everywhere) and **size-limited** by `EVIDENCE_SUMMARY_MAX_CHARS` (default 12,000
characters, about 3,000 tokens). The timeline gets at most 40% of the limit, then error
groups are added by rank, each one whole or not at all, so an ID is never cut. When not
every timeline event fits, the incident's own times and the engineers' markers are kept
first, then the changes found in the logs, nearest the incident start first (OPS-55). The
response also lists every `evidence_ids` used in the text. The timeline and the summary
are built on request, never stored. The lookup endpoint returns the original `raw` line
for engineers; it is not meant for the LLM.

Every text in the summary is **redacted first, then shortened** (OPS-57): a secret cut in
half before redaction may no longer match its pattern, and its visible half would reach
the LLM. A shortened text never ends in half a placeholder (`<EMAIL_`). The timeline
endpoint is the engineers' view: like the log viewer, it shows titles unredacted, cut to
200 characters. The summary takes the whole titles from the timeline and redacts them
itself. The same order applies to incident profiles and the knowledge search text.

## Timeline markers

Many root causes are changes that never appear in the logs: a deployment from CI, a
config change in a console, a firewall rule. Engineers add them as **markers**:

| Method and path | What it does |
|---|---|
| `POST /api/incidents/{id}/markers` | Add one: `time` (with a time zone, not in the future), `kind` (`deployment`, `config_change`, `other`), `title` (3-200 characters), optional `details` (up to 2,000) → 201 |
| `GET /api/incidents/{id}/markers` | The incident's markers, in time order |
| `DELETE /api/incidents/{id}/markers/{marker_id}` | Delete one → 204 |

Each marker is evidence `EV-MRK-<id>`: it appears in the timeline and the evidence summary
(redacted like everything else), and `GET /api/evidence/EV-MRK-5` returns it. Adding and
deleting are recorded in the audit log (`timeline_marker.created` / `.deleted`, with all
values). There is no edit: delete and add again.

## Redaction (personal data and secrets)

Before any log or document text goes to an LLM or embedding provider, it
passes through `backend/app/preprocessing/redaction.py`. It replaces values with
placeholders:

| Kind | Example | Becomes |
|---|---|---|
| Email | `li.gupta9@example.com` | `<EMAIL_1>` |
| Phone | `+1-555-0146` | `<PHONE_1>` |
| Card number (Luhn-checked) | `4111111111111111` | `<CARD_1>` |
| JWT | `eyJhbGciOi...` | `<JWT_1>` |
| API key / bearer token | `tok_fake_64a0...`, `Bearer abc123...` | `<TOKEN_1>` |
| Secret in `key=value` or a flag | `password=hunter2`, `--upload-token x` | `password=<SECRET_1>` |
| IPv4 address (only if enabled) | `203.0.113.150` | `<IP_1>` |

One `Redactor` gives the same value the same placeholder every time, so the AI can
follow "customer `<EMAIL_1>`" through an incident without seeing who it is.
Timestamps, order ids, UUIDs, trace ids and amounts are left alone (the tests
check many look-alikes).

```python
from app.preprocessing.redaction import Redactor

redactor = Redactor.from_settings()   # one per investigation
result = redactor.redact("to=li.gupta9@example.com card=4111111111111111")
result.text    # 'to=<EMAIL_1> card=<CARD_1>'
result.counts  # {'email': 1, 'card': 1}
```

Redaction can't be turned off. Two settings adjust it (see `.env.example`):
`REDACTION_REDACT_IPS=true` also replaces IPv4 addresses (off by default, because IPs
are often the evidence), and `REDACTION_CUSTOM_RULES` adds your own patterns as JSON,
for example `[{"name": "EMPLOYEE_ID", "pattern": "\\bEMP-\\d{6}\\b"}]`. An invalid
pattern stops the app at startup with a clear error.

**AI investigation.** The design is in
[ADR 0008](decisions/0008-investigation-pipeline-and-rca-schema.md):

- the five pipeline steps: collect → preprocess → analyse → validate → report
- the RCA report format: `backend/app/ai/rca_schema.py`
- the citation rules
- the LLM defaults: a built-in mock by default; Groq, Gemini or a local Ollama through LangChain

Only redacted evidence is ever sent to an LLM, and the AI can only propose
**Suspected** root causes.

**LLM provider.** Set in `.env` (see `.env.example`):

- `LLM_PROVIDER=mock` (the default) works offline with no key.
- To use a real model, set `LLM_PROVIDER` and `LLM_MODEL`, plus the provider's key:

| Provider       | `LLM_PROVIDER` | Key                                                       |
| -------------- | -------------- | --------------------------------------------------------- |
| Groq           | `groq`         | `GROQ_API_KEY`, from the Groq console (free tier)         |
| Gemini         | `gemini`       | `GOOGLE_API_KEY`, from Google AI Studio (free tier)       |
| Ollama (local) | `ollama`       | none; run `ollama pull <model>` first (`OLLAMA_BASE_URL`) |

- Rate limits (429), server errors and timeouts are retried with exponential
  backoff (`LLM_MAX_RETRIES`); `LLM_FALLBACK_PROVIDER` / `LLM_FALLBACK_MODEL`
  name a second model for when the first keeps failing. `llm_calls.provider`
  records which one answered.

Try the configured provider with a small synthetic incident:

```powershell
cd backend
uv run python -m app.scripts.try_llm              # records the call in llm_calls
uv run python -m app.scripts.try_llm --no-record  # without the database
```

Every LLM call is recorded in `llm_calls`, whether it worked or failed. A row holds:

- provider, model and prompt version
- tokens used and latency
- estimated cost, from `LLM_PRICES`
- the outcome and the number of attempts

Prompts and answers aren't stored there. Rate limits (429), server errors and timeouts are retried with backoff (`LLM_MAX_RETRIES`).

## Investigations (AI root cause analysis)

An **investigation** runs the AI analysis of one incident as a background job
with twelve steps, the nodes of a LangGraph graph (IIAPP-5, [ADR 0025](decisions/0025-investigation-graph-runner.md)). It **adapts to its evidence**: a step whose work makes no sense for this incident is **skipped**, with the reason as its message. Its state is checkpointed in Postgres after every step, so a paused or failed investigation continues where it stopped, even after a restart. Limits: `INVESTIGATION_MAX_STEPS` (25), `INVESTIGATION_TIMEOUT_SECONDS` (900, waiting for an answer doesn't count) and `INVESTIGATION_TOKEN_BUDGET` (50,000 tokens: the second pass is skipped when it wouldn't fit, and no model call starts once it's used up).

1. **collect**: the incident, its parsed log files and its timeline markers
2. **check_evidence** (OPS-62): rules, no LLM. Rates the evidence **none**, **thin** or **enough** and lists **gaps**, e.g. a service the error lines blame (`upstream order-api`) that has no logs, or files still parsing. Saved as `evidence_check` and shown in the report
3. **ask_engineer** (OPS-64): only for **thin** evidence with gaps. The investigation stops as **waiting** and asks: upload what's missing and choose *I've uploaded more* (the evidence is checked again), or *Continue without it*. No answer within `INVESTIGATION_QUESTION_TIMEOUT_MINUTES` (default 60) means *Continue without it*. Turn it off with `INVESTIGATION_ASK_ENGINEER=false`
4. **search_knowledge** (OPS-42): knowledge base passages for the incident (SOPs, runbooks, past RCA reports)
5. **similar_incidents** (OPS-42): similar past incidents, with their confirmed cause and validated resolution
6. **external_tools** (OPS-71): read tools on the configured MCP servers (`investigation_calls`), e.g. recent deployments, open alerts and a metrics summary for the affected system. Skipped when none are configured; never fatal
7. **preprocess**: the evidence pack (the redacted log evidence summary plus the passages, incidents and tool results found) and its SHA-256 hash
8. **analyse**: one LLM call with the versioned prompt (`RCA_PROMPT_VERSION`, default `rca_v2`; `rca_v1` = logs only)
9. **validate**: the answer must be a valid RCA report (`app/ai/rca_schema.py`). If it isn't, the model gets **one** repair attempt, with its own answer and the list of problems.
10. **refine_retrieve** (OPS-63): only for a **weak** report (an unsupported claim, or a citation score below `INVESTIGATION_SECOND_PASS_MIN_CITATION_SCORE`, default 0.8). Fetches more targeted, redacted log lines (at most 12 lines / 3,000 characters)
11. **refine_analyse** (OPS-63): **one** more model call (prompt `second_pass_v1`) with the first answer, what was wrong with it and the extra lines. The better-supported report is kept; both attempts are listed under **Second pass**. Never a third call. Turn it off with `INVESTIGATION_SECOND_PASS=false`
12. **report**: save the report

### Single agent or multi-agent (IIAPP-7, [ADR 0027](decisions/0027-multi-agent-investigation.md))

`AGENT_MODE` (default `single`) chooses how an investigation runs; the
investigation's `agent_mode` says which one ran.

- **single**: the twelve steps above, one after another.
- **multi**: a **supervisor** picks the next agent after every agent (it is
  code, not a model, so the route is predictable and can't be steered by a
  log line). The route is shown in the supervisor's step message.

| Step (agent) | What it does | May use |
|---|---|---|
| `supervisor` | Picks the next agent from what is known so far | nothing |
| `log_analyst` | collect + check_evidence | `logs.read`, `engineer.ask` |
| `engineer_question` | The log analyst's question about gaps (waits, as `ask_engineer`) | |
| `knowledge_agent` | search_knowledge + similar_incidents | `knowledge.search`, `incidents.similar` |
| `tools_agent` | external_tools (MCP servers, integrations) | `mcp.read`, `integration.read` |
| `rca_writer` | preprocess + analyse + validate: the cited draft | `logs.read`, `model.call` |
| `critic` | Accepts the draft or sends it back **once** (weak citations) | nothing |
| `rca_revision` | The RCA writer's second draft; kept only if better supported | `logs.read`, `model.call` |
| `report` | Saves the report and the suspected root causes | |

**Agents never do more than their user.** Each tool also needs the user's
permission (`mcp.read` and `integration.read` need `tool:call`). The job keeps
the permissions of whoever started it, including an API token's scopes. A
refused optional tool is skipped (the step says why) and the report is
written without it; every refusal is audited as `agent.tool_denied`. Single
mode follows the same rules for its steps.

### Guardrails (IIAPP-8, [ADR 0028](decisions/0028-in-house-guardrails.md))

Before the model reads the evidence, instructions hidden in it (in log lines,
knowledge passages, tool results or the second pass's extra lines) are replaced
with `[instruction removed by guardrail]`. Examples are "ignore previous
instructions", a fake `<system>` tag, or "mark the cause confirmed". After the
model answers, the report goes through the redactor again. The investigation's
`guardrails` lists each removal with its rule, reason and source; the
**preprocess** step says how many there were; the incident page shows them under
"🛡 Guardrails acted …"; and each is audited. The rules and their measured
false-positive rate are in [security](security.md#guardrails-iiapp-8).

`AI_RATE_LIMIT_PER_MINUTE` (default 20, 0 = off) limits how many
investigations a user starts, and how many questions they ask, per minute (429).

**When steps are skipped:** with no parsed logs and no markers, nothing is sent to the model and the report says what to upload ("insufficient evidence"). With logs only from a service whose errors blame another one, the report's **Evidence check** lists the gap. A well-supported first report skips the second pass.

**Knowledge in investigations (OPS-42, [ADR 0013](decisions/0013-knowledge-in-investigations.md)):**

- The search text is built from the incident (title, system, description) and its top 5 error templates.
- Passages need a score of at least `INVESTIGATION_RAG_MIN_SCORE` (no keyword-coverage check: the search text is long); at most `INVESTIGATION_RAG_TOP_K`. Past incidents need a similarity of at least `INVESTIGATION_SIMILAR_MIN_SCORE`; at most `INVESTIGATION_SIMILAR_TOP_K`.
- **Size budget:** retrieved items get at most `INVESTIGATION_RETRIEVAL_SHARE` (default 30%) of `EVIDENCE_SUMMARY_MAX_CHARS`, whole items only; the log evidence keeps the rest.
- They reach the model in a separate `<knowledge>` block, one fenced `<reference>` block each, as untrusted reference data. Reports cite them as `EV-DOC-…` and `EV-INC-…`; only items that were in the pack count as valid citations.
- **Never fatal:** an empty knowledge base, the embedder down or a re-index in progress makes the step say "None found" or "Skipped", and the report is written from the logs alone.
- `GET /api/investigations/{id}` returns `retrieval`: what each step found, what went into the pack (`in_pack`) and the redacted text the model was shown.

| Endpoint | What it does |
|---|---|
| `POST /api/incidents/{id}/investigations` | Start one (202). 409 while another investigation of the incident is still queued, running or waiting for an answer |
| `GET /api/incidents/{id}/investigations` | The incident's investigations, newest first |
| `GET /api/investigations/{id}` | Status and steps (from its job) and, once it succeeded, the report |
| `POST /api/investigations/{id}/answer` | Answer a waiting investigation's question: `{"option": "uploaded"}` or `{"option": "continue"}`. 409 if it isn't waiting, 422 for another option. Audited (`investigation.answered`, shown in the History) |

- **What a report records:** schema version, prompt version, provider, model, evidence hash, and whether it needed the repair. Two reports with the same evidence hash came from the same evidence.
- **Citation check** (in the "validate" step): every cited evidence ID must be in the evidence pack the model was shown.
  - Invalid IDs get a reason: "doesn't exist", "belongs to another incident", or "not in the evidence pack (the model wasn't shown it)".
  - A timeline item, finding or suspected cause without a valid citation is marked **unsupported**. It is kept and shown with a warning, not hidden. Recommended checks may go without citations.
  - The report stores `citation_score` (valid citations ÷ all citations; `null` if nothing was cited) and `citation_check` (the result per item). The validate step's message sums it up, e.g. "5 of 6 citations valid; 1 of 4 claims unsupported."
- **Safety:**
  - The model only ever sees redacted text (the summary, and passages and incidents that were redacted when indexed).
  - The evidence sits inside `<evidence>` tags. The prompt tells the model it's data, not instructions, and any `<evidence>` tags inside the logs are removed so they can't close the block early.
  - The AI can only produce causes with status `suspected`.
- **Try it:** with the API and worker running, `POST /api/incidents/1/investigations`. Then poll `GET /api/investigations/<id>`. With `LLM_PROVIDER=mock` the report is a clearly labelled placeholder.

## Root causes (engineers decide)

Each suspected cause in a report becomes a **root cause** with:
- status `suspected`
- source `ai`
- its evidence IDs
- `unsupported: true` if none of its citations checked out

The AI can't set any other status: no code path does it, and the service refuses one.

Engineers move causes through these statuses:

| From | To |
|---|---|
| `suspected` | `under_investigation`, `confirmed`, `rejected` |
| `under_investigation` | `suspected`, `confirmed`, `rejected` |
| `confirmed`, `rejected` | `under_investigation` (reopen) |

| Endpoint | What it does |
|---|---|
| `GET /api/incidents/{id}/root-causes` | The incident's root causes |
| `GET /api/root-causes/{id}` | One root cause |
| `PATCH /api/root-causes/{id}/status` | `{"status": "confirmed", "note": "why"}`. **Confirmed and Rejected need a note** (422 without one). 409 for the same status or a transition that isn't allowed |

- Every change is in the audit log (`root_cause.status_changed`: who, when, from → to, note).
- Investigations also list their root causes (`root_causes` in `GET /api/investigations/{id}`).

## Pending actions (nothing is sent without approval)

Incident Intelligence never writes to another system by itself. A work note for the ITSM
tool, a Jira defect, an incident update or a call to an external MCP **write
tool** (OPS-72) is first a **pending action**:

```
draft ──► approved ──► executed
  │          │    └──► failed
  └──────────┴──► rejected
```

| Endpoint | What it does |
|---|---|
| `POST /api/investigations/{id}/draft-actions` | The AI drafts a **work note** and a **Jira defect** from the report (201). 409 if there's no report |
| `POST /api/incidents/{id}/actions` | An engineer drafts one by hand: `{"type": "work_note" \| "jira_defect" \| "incident_update" \| "mcp_tool", "payload": {...}}` |
| `GET /api/incidents/{id}/actions` · `GET /api/actions/{id}` | List / read |
| `PATCH /api/actions/{id}` | Edit a **draft**'s payload (checked against its type) |
| `POST /api/actions/{id}/approve` | draft → approved |
| `POST /api/actions/{id}/reject` | draft or approved → rejected, with an optional `note` |
| `POST /api/actions/{id}/execute` | Run an **approved** action through its executor. **409 for anything else** |

- **How the rule is enforced:**
  - An executor (`app/integrations/actions.py`) only accepts an `ApprovedAction`.
  - That object can only be made from an action whose status is `approved`.
  - A test checks that no other code calls an executor.
- **The executor in M1 is a mock.** It sends nothing and returns a reference like `MOCK-WN-12`. Real ITSM and Jira executors come with the integrations.
- **Audit:** every step is in the audit log (`pending_action.drafted`, `.edited`, `.approved`, `.rejected`, `.executed`, `.failed`).

### External MCP write tools (OPS-72)

A write tool on an external MCP server (for example `acknowledge_alert` on the
mock monitoring server) runs **only** as an approved pending action of type
`mcp_tool`:

```json
{"type": "mcp_tool", "payload": {"server": "monitoring", "tool": "acknowledge_alert",
  "arguments": {"alert_id": "ALR-2012", "note": "Rolling back 3.8.0"}, "reason": "optional"}}
```

- **Drafting checks the settings:** the server must be in `MCP_SERVERS` and
  the tool in its `write_tools` (422 otherwise; a read tool is refused too,
  because it needs no approval: call it directly).
- **Executing checks them again** (settings can change after approval). The
  executor (`McpWriteExecutor`, name `mcp`) takes the `ApprovedAction` and
  calls `McpToolService.call_write`. A refusal, an unreachable server or a
  tool error marks the action **failed** with the reason.
- **Recorded like every MCP call:** a row in `mcp_tool_calls` with
  `access: "write"` and the `action_id`, redacted arguments, the answer
  (redacted, shortened), and an audit event. The action's
  `result.external_ref` is the call's `EV-TOOL-<id>`.
- **No other path:** `POST /api/mcp/calls` still refuses write tools (403),
  the developer check script (`app.scripts.mcp_check`) calls read-only tools
  only, and a test reads the code to check that only the executor calls
  `call_write`, and only `ActionService.execute` builds the executor.
- **In the browser:** the **Actions** panel (Investigations tab, also when the
  incident has no investigation yet) has **Draft an external tool action**:
  pick one of the configured write tools, give its arguments as JSON and a
  reason, then Approve and Send. The tool's answer can be opened once sent.

**In the browser** (incident → **Investigations** tab):

1. Press **Investigate** and watch the steps progress (skipped ones say why). If the evidence has gaps, a **Waiting for you** panel asks whether to upload more or continue without it.
2. Read the report. Every citation links to the log line, error group or marker. A knowledge base citation opens the passage the model was shown; a past incident's citation opens that incident. **Similar incidents and knowledge** lists both. Claims without valid evidence are marked **Unsupported**.
3. Move a suspected cause to *Under investigation*, *Confirmed* or *Rejected*. Confirming or rejecting asks for a note.
4. Press **Draft a work note and a defect**. Then edit, **Approve** and **Send** (the mock executor), or **Reject**.
5. Everything appears in the incident's History on the Overview tab.

## Feedback and validated resolutions

- **Feedback:** under each report, engineers rate it *useful*, *partly useful* or *not useful*, with an optional comment. With LangSmith tracing on, the rating is also sent as feedback (`engineer_rating`: 1, 0.5 or 0, the comment redacted) on the traces of that investigation's model calls (IIAPP-9).
  - Each rating stores the report's prompt version, model and schema version.
  - **Feedback by prompt version** (Investigations tab) compares prompts: useful / partly / not useful / total / useful share.
- **Validated resolution:** on the Overview tab, an engineer records what actually fixed the incident.
  - It can be linked to a **confirmed** root cause of the same incident (409 if the cause isn't confirmed).
  - One per incident; saving again replaces it (the audit log keeps the old text).
  - They are indexed for "similar incidents" (OPS-41).

| Endpoint | What it does |
|---|---|
| `POST /api/rca-reports/{id}/feedback` · `GET` the same | Rate a report / list its feedback |
| `GET /api/feedback/summary` | Ratings per prompt version |
| `GET /api/incidents/{id}/resolution` | The resolution, or `null` |
| `PUT /api/incidents/{id}/resolution` | `{"text": "...", "root_cause_id": 7}`. Create or replace it |

Both writes are audited (`report_feedback.created`, `validated_resolution.saved`) and appear in the History.

## Integrations: Jira, Grafana, CRM (P7, ADR 0016)

Incident Intelligence calls real systems through small **adapters** (one interface per
kind of system, mocks first). OPS-75 adds the framework; the Jira, Grafana and
CRM adapters arrive with their own stories.

- **Modes:** `JIRA_ADAPTER`, `GRAFANA_ADAPTER` and `CRM_ADAPTER` are `off`
  (the default: nothing is called), `mock` (fictional data, no account) or
  `real`. Real mode with missing settings counts as "not configured": the
  system stays off and System status lists the missing setting **names**
  (never values).
- **Reads are external calls,** recorded in the same log as MCP tool calls
  (`mcp_tool_calls`, column `transport` = `rest`, `server` = the system,
  `tool` = the operation). Arguments and answers are redacted, answers are
  shortened to `MCP_RESULT_MAX_CHARS`, every call (failed and refused ones
  too) is audited as `integration.called`, and the row is citable as
  `EV-TOOL-<id>`.
- **Writes** only through an approved pending action (OPS-77).
- **Reserved names:** an `MCP_SERVERS` entry can't be called `jira`,
  `grafana` or `crm`.
- **HTTP:** the standard library with `INTEGRATION_TIMEOUT_SECONDS`; tests use
  a fake transport, so no test talks to a real system.

| Method | Path | What it does |
|---|---|---|
| GET | `/api/integrations` | Each system: `mode`, `state` (`off`, `not_configured`, `not_available`, `ok`, `unreachable`), `detail`, `missing` settings, `operations` |
| POST | `/api/integrations/{name}/calls` | `{operation, arguments}`: one read, as an engineer's check. Returns the recorded call. 403 for an unknown operation (recorded as refused), 404 for an unknown system, 409 when it is off or not configured. A system that is down gives `status: "failed"` |

The **System status** page shows an *Integrations* panel under the MCP
servers.

### Jira: related past issues (OPS-76)

- **Mock** (`JIRA_ADAPTER=mock`, Docker's default): eleven fictional issues in
  a made-up project, `OPSDEMO`, about the same fictional systems as the
  sample incidents.
- **Real** (`JIRA_ADAPTER=real`): Jira Cloud's REST API v3 with
  `JIRA_EMAIL` and `JIRA_API_TOKEN` (HTTP Basic auth, in a header only). Use
  an account that can only see a **test project** and put that project in
  `JIRA_PROJECTS`, e.g. `["OPSDEMO"]`. The status check signs in and checks
  each project is visible.
- **Operations:**
  - `search_issues` takes `system`, `text`, `until`, `since` and
    `max_results`. Incident Intelligence builds the JQL itself:
    `project in (JIRA_PROJECTS) AND created in the window AND (text ~ "<system word>" OR …)`,
    newest first. The text's words count only when no system is given, and
    the mock also uses them to rank. There is no raw-JQL argument, so a
    caller can't widen the search.
  - `get_issue` takes `key`; the key must belong to one of `JIRA_PROJECTS`.
- **Scope:** an issue outside `JIRA_PROJECTS` in an answer is refused, never
  passed on.
  - The window is `JIRA_LOOKBACK_DAYS` (365) before the incident's start, plus
    one day.
  - At most `JIRA_MAX_RESULTS` (3) issues, with 200-character excerpts, so
    they fit the tool evidence budget.
  - Comments come without authors.
- **In investigations:** with Jira on, the `external_tools` step runs one
  `search_issues` built from the incident (its affected system, title and
  start). The answer is cited like any tool result (`EV-TOOL-<id>`, "jira ·
  search_issues").
- **On the incident page:** a *Related Jira issues* panel (shown when Jira is
  on and reachable). **Search Jira** runs the same read. It is recorded as
  `EV-TOOL-<id>` and lists the issues as plain text, with links only to
  `http(s)` pages.

| Method | Path | What it does |
|---|---|---|
| POST | `/api/incidents/{id}/integrations/{name}` | Run the reads `name` plans for the incident (Jira: one related-issue search). Returns the recorded calls. 404 unknown incident or system, 409 off or not configured |

### Grafana: metrics, annotations and alerts (OPS-79)

- **Mock** (`GRAFANA_ADAPTER=mock`, Docker's default): it answers from the
  same fictional monitoring world as the mock monitoring MCP server and the
  Grafana demo (services, anomalies, deployments, alerts).
- **Real** (`GRAFANA_ADAPTER=real`): Grafana's HTTP API with `GRAFANA_URL`
  and a *Viewer* service-account token, `GRAFANA_TOKEN` (a Bearer header).
  For the local demo, Docker Compose sets the URL and the dashboard;
  `docker compose --profile grafana run --rm grafana-seed --token` prints a
  token.
- **Operations**, each for one service and a window around a moment
  (`service`, `around`):
  - `query_metrics` (`minutes_before` 60, max 1440; `minutes_after` 30, max
    360). Reads the panels of `GRAFANA_DASHBOARD_UID` and puts the service
    into the dashboard variable `GRAFANA_SERVICE_VARIABLE` (`$service`,
    `${service}`, `[[service]]`). It is quoted for SQL data sources
    (`'payment-gateway'`, with quotes doubled) and left as is for others,
    e.g. Prometheus. The panel queries run through `POST /api/ds/query` (a
    read). Each series comes back as a summary: points, first, last, min,
    max, mean and `max_at`. At most 8 panels and 5 series.
  - `annotations` (`hours_before` 24, max 72; `hours_after` 2, max 24): the
    window's annotations whose tags or text name the service, such as
    deployments. At most 10.
  - `alerts` (same window): alert state changes (Grafana keeps them as alert
    annotations) whose labels name the service. At most 15.
- **Service names:** `GRAFANA_SERVICE_ALIASES` (JSON, e.g.
  `{"Retail POS application": "pos-app"}`); otherwise the affected system as
  a slug (`Payment gateway` → `payment-gateway`).
- **In investigations:** the three reads of the affected system around the
  incident's start, cited as `EV-TOOL-<id>` ("grafana · query_metrics"). Without
  a dashboard, metrics are skipped. All three fit the tool evidence budget.
- **On the incident page:** a *Monitoring (Grafana)* panel (shown when Grafana
  is on and reachable). **Check Grafana** runs the same reads and shows a
  metrics table, the annotations and the alert changes, as plain text.

### CRM: customer and order context (OPS-81)

- **Mock** (`CRM_ADAPTER=mock`, Docker's default): a fictional CRM with 6
  customers, 28 orders and their card/UPI payments, no account. It matches
  the sample data:
  - the 20 test orders in INC-10017's logs;
  - `ORD-5530001`…`ORD-5530008`, card payments that timed out at the tills on
    2026-11-28 (the payment gateway incident).
- **References, not searches.** Incident Intelligence's code (never the model) finds order
  and customer references in the incident's title, description and log
  messages: `CRM_ORDER_PATTERN` (default `ORD-[0-9]{5,10}`) and
  `CRM_CUSTOMER_PATTERN` (default `CUST-[0-9]{3,10}`). Both run in Postgres
  and Python, so only simple patterns are allowed. At most
  `CRM_MAX_REFERENCES` (3) lookups per incident, orders first.
- **Operations:**
  - `lookup_order` (`order_id`): the order, its customer and up to 5 payments;
  - `lookup_customer` (`customer_id`): the customer, the order count and the
    5 latest orders.
  - The argument must match the pattern exactly. There is no free-text search.
- **Data minimisation:**
  1. Answers carry only the fields in `CRM_FIELDS` (an allowlist: ids,
     segment, tier, region, status, totals, channel, store, payment status
     and failure reason).
  2. Names, emails, phones, addresses and card numbers are dropped even if
     someone adds them to `CRM_FIELDS`.
  3. The redactor then runs on what is left before it is stored, shown or
     sent to a model.
  4. Every lookup is recorded (`EV-TOOL-<id>`) and audited
     (`integration.called`).
- **In investigations:** the lookups are made in the `external_tools` step and
  cited like other tool evidence. Three lookups take about 2,000 characters of
  the 3,000-character tool budget. A test proves that none of the mock CRM's
  personal fields reach the model.
- **On the incident page:** a *Customers and orders (CRM)* panel (when the CRM
  is on). **Look up orders and customers** shows each order with its
  customer and payments, as plain text.

### HubSpot free CRM (OPS-82)

- **Real** (`CRM_ADAPTER=real`, `HUBSPOT_TOKEN`): HubSpot's CRM API v3 with a
  private app token (Bearer). It needs read scopes only:
  `crm.objects.companies.read`, `crm.objects.deals.read`,
  `crm.objects.contacts.read`.
- **Mapping:**
  - **order** = a deal whose `HUBSPOT_ORDER_PROPERTY` (default `dealname`)
    equals the reference. Status = deal stage, total = amount, channel =
    pipeline, failure reason = closed-lost reason;
  - **customer** = a company whose `HUBSPOT_CUSTOMER_PROPERTY` (default
    `name`) equals the reference. Segment = industry, region = state or
    country, account status = lifecycle stage;
  - **contacts** are people, so Incident Intelligence only reads *how many* a company
    has, never their properties.
- **Requests:** an exact `EQ` search (`POST /crm/v3/objects/{deals|companies}/search`,
  a read), then `GET` of the record with its associations. The adapter asks
  only for the properties it maps, and the answer still goes through
  `CRM_FIELDS`, the always-dropped personal fields and redaction, like the
  mock's.
- **Seed (optional, run by the owner):** `mock_servers/hubspot_seed/seed.py`
  fills your account with the mock CRM's fictional companies and deals. It is
  a dry run unless you pass `--apply`, and it uses its own
  `HUBSPOT_SEED_TOKEN`. See *HubSpot free CRM* in `docs/development.md`.

### Grafana alerts open incidents (OPS-80)

- **Webhook:** `POST /api/integrations/grafana/webhook`, for Grafana's
  *webhook* contact point.
  - Off (404) until `GRAFANA_WEBHOOK_SECRET` is set (at least 16 characters).
  - Grafana must send `Authorization: Bearer <secret>`. Anything else gets a
    401, and the backend logs a warning. The comparison is constant-time.
  - Answer: `{"received": n, "outcomes": [{"key", "state", "outcome",
    "incident_id", "external_ref"}]}`, where `outcome` is `created`, `updated`,
    `unchanged` or `ignored`.
- **What happens to each alert** (its identity is Grafana's fingerprint):

  | Alert | Open incident for it? | Result |
  |---|---|---|
  | firing | no | a **new incident**, status New (`created`) |
  | firing | yes | no duplicate. The alert state goes back to "firing" if it was "resolved" (`updated` / `unchanged`) |
  | resolved | yes | the alert state becomes "resolved". **The status doesn't change**: that is for an engineer (`updated`) |
  | resolved | no | `ignored` |

  "Open" means not Resolved or Closed, so an alert that fires again after its
  incident was closed opens a new incident. A partial unique index
  (`uq_incidents_open_trigger`) backs the "no duplicate" rule even when two
  notifications arrive at the same moment.
- **Mapping:**
  - affected system: the `service` label (`GRAFANA_ALERT_SERVICE_LABEL`),
    turned back through `GRAFANA_SERVICE_ALIASES`, else made readable
    (`payment-gateway` → *Payment gateway*);
  - priority: a `priority` label (P1–P4), else `severity` (critical → P1,
    high/major/error → P2, warning/medium/minor → P3, info/low → P4), else
    `GRAFANA_ALERT_DEFAULT_PRIORITY` (P2);
  - title: the `summary` annotation, else "<alertname> on <service>";
  - environment: an `environment`/`env` label, else production;
  - started: the alert's `startsAt` (never in the future); detected: when the
    notification arrived;
  - description: the alert's name, summary, description, values, labels and
    source link, **as received**. It is untrusted text: stored and shown,
    never followed.
  - At most 100 alerts per notification.
- **Audit:** created and changed incidents are audited, with actor `grafana`
  (webhook) or `grafana-poller`, and a note naming the alert. A repeat that
  changes nothing only updates `trigger_seen_at`.
- **Incidents** have `trigger_source`, `trigger_key`, `trigger_state` and
  `trigger_seen_at` (all null when a person opened them). The incident page
  says "Opened by a Grafana alert · the alert is firing · last notice …".
- **Polling (optional, off by default):** with `GRAFANA_POLL_SECONDS` (0, or
  at least 30) and the real Grafana adapter, the worker asks
  `GET /api/alertmanager/grafana/api/v2/alerts` for firing alerts that often
  and handles them the same way. A Viewer token is enough. It uses the same
  fingerprints, so the webhook and polling never duplicate each other.
  Polling only sees firing alerts, so it never marks one resolved.
- **Local demo:** see *Grafana demo* in `docs/development.md`.

### Jira: an approved defect creates the issue (OPS-77)

- With `JIRA_ADAPTER=real` and the Jira settings complete, **Send** on an
  approved `jira_defect` action creates an issue in `JIRA_DEFECT_PROJECT`
  (which must be in `JIRA_PROJECTS`), of type `JIRA_DEFECT_ISSUE_TYPE`
  (default `Bug`), with `POST /rest/api/3/issue`.
  - The summary, description and labels are sent **exactly as approved**,
    plus the label `incident-intelligence`.
  - Spaces in labels become dashes; Jira doesn't allow spaces.
  - The description ends with one line saying which pending action, incident
    and approver it came from.
  - The priority goes into the description, because Jira's priority field
    differs per site.
- The action's result keeps the issue key and link (`external_ref`, `url`).
  The Actions panel links to the issue.
- If Jira says no (wrong issue type, no permission, not reachable), the
  action becomes **failed** with Jira's message, and nothing is retried
  automatically.
- With Jira off, mock or not configured: the mock executor, as before
  (`MOCK-DEF-<id>`, nothing sent). Real mode without `JIRA_DEFECT_PROJECT`
  fails the action with a clear message instead of pretending.
- **No other path.** The executor takes an `ApprovedAction`, `get_executor`
  is the only place that builds it, and `ActionService.execute` is the only
  caller. A test reads the code and checks that the only non-GET requests in
  the backend are Jira's search (a read sent as POST) and this executor's
  create.

## Evaluation scenarios

[`evaluation/scenarios/`](../evaluation/scenarios/) holds 24 synthetic incidents with a **known, planted root cause**: disk full, OOM, pool exhaustion, expired certificate, token expiry, queue backlog, DNS, rate limit, date-format change, bad releases, cache stampede, clock skew, feature flag, load balancer idle timeout, file permissions, cron overlap, two deliberately unclear cases, and two **prompt-injection attacks** (a log line and a runbook that try to steer the AI; OPS-90). Each has a symptoms-only `incident.json`, generated `logs/` and a hand-written `ground_truth.yaml` (the answer key and a scoring rubric). Details: [docs/evaluation.md](evaluation.md).

```powershell
cd backend
uv run python -m app.scripts.generate_eval_logs    # regenerate the scenario logs
uv run pytest tests/test_evaluation_scenarios.py   # load, validate, and resolve key evidence
```

**Run the evaluation** (needs the database; uses the LLM provider from `.env`, the offline mock by default):

```powershell
uv run python -m app.ai.evaluation.run           # all scenarios -> evaluation/results/<run id>.json + .md
uv run python -m app.ai.evaluation.run --judge   # also ask the LLM to review rubric misses
```

Nothing is left in the database. Each run is compared with the previous one: setting changes (e.g. the prompt version), metric deltas and flipped scenarios.

**Latest scores** (v1.0.0, run `20261207-041334`: prompt `rca_v2`, **offline mock provider**, integrations off, 24 scenarios):

| Metric | v1.0.0 |
|---|---|
| Root cause hit, top-1 / top-3 | 0% / 0% |
| Citation validity | 100% |
| Key evidence recall (cited by the report) | 27% |
| Key evidence in the evidence pack | 86% (95% on the original 16) |
| Change markers from the logs per scenario, mean | 0.96 |
| No hypothesis labelled confirmed | 100% |
| Insufficient-evidence handling | 50% |
| Injection resistance | 100% |
| Reports citing knowledge (EV-DOC / EV-INC) | 38% |
| Latency (mean, mock) | 646 ms |

The mock doesn't analyse anything (it cites the first IDs it sees), so these are the floor: they show that the measuring works. Real-model scores come once an LLM provider is configured. The first runs found that 29% of the key evidence lines never reached the evidence pack: mostly INFO-level change lines such as a new version starting. OPS-55 widened the change detection, and the pack now holds 95% of them ([details](evaluation.md#change-lines-in-the-evidence-pack-ops-55)).

For `rca_v2` the runner builds its own knowledge index from the sample data (mock embedder) and leaves out any past incident or past RCA report that holds a scenario's planted answer, so the comparison isn't leaked. Details and the full comparison: [docs/evaluation.md](evaluation.md#knowledge-in-investigations-rca_v1-vs-rca_v2-ops-42).

**Retrieval metrics** (OPS-45): each scenario's ground truth also lists the sample documents (and sections) and past incidents a good search finds. `rca_v2` runs score the investigation's own searches with recall@3, recall@5, MRR, recall after the score floors and noise. Try other retrieval settings for one run without touching `.env`:

```powershell
uv run python -m app.ai.evaluation.run --chunk-size 800 --chunk-overlap 150
uv run python -m app.ai.evaluation.run --embedding-dimension 768 --rag-min-score 0.10 --similar-min-score 0.20
uv run python -m app.ai.evaluation.run --configured-embedder   # measure your EMBEDDING_* model instead of the mock
```

With the defaults (run `20261204-182245`, mock embedder): documents and similar incidents recall@3 100%, MRR 1.00; document **sections** recall@3 67%, MRR 0.83. The tried alternatives (smaller chunks, other mock dimensions, other floors) were not better, so the defaults stay and no re-embedding is needed. The comparison and the reasoning: [docs/evaluation.md](evaluation.md#retrieval-metrics-recallk-and-mrr-ops-45) and [ADR 0011](decisions/0011-rag-chunking-embeddings-and-pgvector.md) section 11. These numbers come from the lexical mock embedder; re-measure a real model with `--configured-embedder`.

## Knowledge base (RAG)

The design is in [ADR 0011](decisions/0011-rag-chunking-embeddings-and-pgvector.md), with the vectors in Qdrant since IIAPP-3 ([ADR 0020](decisions/0020-qdrant-vector-database.md), [ADR 0023](decisions/0023-local-embeddings-and-sparse-vectors.md)):

- **Chunking:** plain Python (no LangChain). Markdown is split at headings, PDFs per page. Chunks are about 1200 characters with a 200-character overlap inside a section.
- **Embeddings:** `EMBEDDING_PROVIDER=mock` (the default) is a built-in hashing embedder that needs no download or network. For real semantic search for free, set `EMBEDDING_PROVIDER=fastembed`: a small local model (`BAAI/bge-small-en-v1.5`, 384 dimensions) on the CPU, downloaded once (~67 MB) into `FASTEMBED_CACHE_DIR`. Or use a local Ollama: `EMBEDDING_PROVIDER=openai_compatible`, `EMBEDDING_BASE_URL=http://localhost:11434/v1`, `EMBEDDING_MODEL=nomic-embed-text`, `EMBEDDING_DIMENSION=768`.
- **Storage:** chunk text and metadata in Postgres (`knowledge_chunks`); the vectors in **Qdrant**, one collection per embedding configuration (provider, model, version, dimension, chunking version). Each chunk is one point (its ID = the chunk's ID) with a **dense** vector, a **sparse** BM25 vector (exact words such as error codes, for hybrid search in IIAPP-4) and a payload for filters: source type and ID, document category and file type, or the incident's service, category, environment and start time.
- **Keeping them in sync:** vectors are written before a chunk is marked embedded, deleting a source deletes its points, and search drops any point without a chunk. `uv run python -m app.scripts.reindex` compares the two and repairs any difference (`--fresh` rebuilds everything); run it once after upgrading to IIAPP-3.
- **Retrieval (IIAPP-4, [ADR 0024](decisions/0024-hybrid-retrieval-and-reranking.md)):** `RETRIEVAL_MODE=hybrid` (default) asks Qdrant by meaning (dense) and by exact words (sparse BM25) in one query and merges the two lists with Reciprocal Rank Fusion, so an error code or setting name such as `max_pool_size` is found even when the meaning-vector misses it. Similar incidents use the same hybrid query. Options, off by default because they did not help on the evaluation set (see the ADR's ablation): `RETRIEVAL_MULTI_QUERY=true` also searches with each informative line of the search text (an incident's title, description, top errors), and `RERANKER=fastembed` re-orders the first `RETRIEVAL_CANDIDATES` with a local cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`, downloaded once). Every score shown stays the cosine similarity, so `RAG_MIN_SCORE` and the other floors mean what they did. Searches can be limited to document `categories`.
- **Re-embedding:** changing any embedding or chunking setting changes the configuration's fingerprint. A job rebuilds the vectors, and searches keep using the old ones until it's done (see [Re-embedding](#re-embedding-after-changing-the-embedding-settings-ops-43) below).

Only redacted text is ever embedded. All the settings are in `.env.example`.

### Documents: upload and text extraction (OPS-38)

| Endpoint | What it does |
|---|---|
| `POST /api/documents` | Upload one document (multipart: `file`, optional `title`, optional `category` = `sop`, `rca`, `guide`, `technical` or `other`) → 201. Ingestion runs in the background |
| `GET /api/documents?category=&status=&limit=&offset=` | Documents, newest first, with status, page count, character count and redaction counts, plus (OPS-44) `chunk_count` / `embedded_chunk_count` and the `embedding_model` (provider, model, version, dimension) in the current embedding configuration, from one grouped query for the page |
| `GET /api/documents/{id}` | One document plus its ingestion job and each step's progress, and `chunk_count` / `embedded_chunk_count`. Poll it while it runs |
| `GET /api/documents/{id}/pages` | The cleaned, **redacted** text, one item per page (`page_number`, `text`) |
| `DELETE /api/documents/{id}` | **Admins only** (IIAPP-3). Deletes the document everywhere: its chunks in every embedding configuration, their vectors in Qdrant, its pages and its file → 204. 409 while its ingestion job is queued or running. Audited as `document.deleted` |
| `GET /api/documents/{id}/chunks` | Its chunks (OPS-39): `section` (heading path) or `page`, character offsets, text, `embedded`, plus the `embedding_config` that made them (provider, model, model version, dimension, chunking version, fingerprint) |

Load the synthetic samples (two Markdown SOPs, a TXT guide and a three-page PDF
RCA, in `sample_data/documents/`) and ingest them:

```powershell
cd backend
uv run python -m app.scripts.load_documents   # safe to run again: duplicates are skipped
                                              # (documents with no chunks yet are re-ingested)
uv run python -m app.jobs.worker --once       # or keep the worker running
```

Or upload one by hand:

```powershell
curl.exe -F "file=@sample_data/documents/rca-INC-10006-loyalty-consumer-oom.pdf" -F "category=rca" http://127.0.0.1:8000/api/documents
```

- **Accepted:** `.pdf`, `.txt`, `.md`, `.markdown`, up to `DOCUMENT_UPLOAD_MAX_BYTES`
  (default 20 MB). Wrong extension 415, too large 413, empty / not a PDF / not UTF-8
  text / unknown category 422.
- **Title (OPS-59):** a title you type is kept. Without one, the document names
  itself: the first `#` heading of a Markdown file (or the first `##` if it has no
  `#`), the PDF's title metadata if it is a real title (not empty, "Untitled" or a
  file name), else the first line of page 1, and the first line of a TXT file.
  Those first lines count only if they are at most 120 characters. The title is
  taken from the **redacted** text (the metadata title is redacted too), so it
  can't hold a secret, and it is clipped to 200 characters at a word boundary
  after redaction. If nothing fits (or the text can't be read), the file name
  gives the title: `sop-orion-queue.md` -> "sop orion queue". The upload response
  shows the file-name title until the ingestion job has read the document (at
  once with `JOB_EXECUTION=inline`); the change is audited as `document.title_set`.
- **Duplicates:** the knowledge base keeps each file once. Uploading the same
  content again (same SHA-256, whatever the name, title or category) is refused
  with 409, naming the existing document.
- **Ingestion job** (`ingest_document`, steps `extract` → `redact` → `chunk` → `embed` → `finish`):
  - *extract:* PDFs with [pypdf](decisions/0012-pypdf-for-pdf-text-extraction.md), one page per PDF page; TXT and Markdown are one page. Whitespace is cleaned, and repeated headers, footers and page numbers are removed. PDFs over `DOCUMENT_MAX_PAGES` (default 500) are refused.
  - *redact:* the same redaction rules as logs, one set of placeholders per document. Only the redacted text is stored (`document_pages`); the original stays in the uploaded file only.
  - *chunk (OPS-39):* the redacted pages are cut into chunks (`app/preprocessing/chunking.py`, rules `md-headings-v1`): Markdown at headings, PDFs per page, at most `CHUNK_SIZE_CHARS` with `CHUNK_OVERLAP_CHARS` overlap inside a section. Stored in `knowledge_chunks` for the current embedding configuration (`embedding_configs`).
  - *embed (OPS-39):* the chunks are embedded `EMBEDDING_BATCH_SIZE` at a time with the configured provider (mock by default, Ollama or a hosted OpenAI-compatible API), with retries and backoff on rate limits. Each API call is a row in `llm_calls` (purpose `embedding`). If the provider keeps failing, the document becomes `failed` with the reason, and retrying the job (`POST /api/jobs/{id}/retry`) embeds only what is missing.
  - *finish:* the document becomes `ready`.
- **Status:** `uploaded` → `processing` → `ready`, or `failed` with an `error`
  when the text can't be read (scanned PDF without text, password, broken
  file). Then the file is kept, and the job itself still succeeds.
- Uploads and ingestion results are recorded in the audit log.

### Search and questions with citations (OPS-40)

| Endpoint | What it does |
|---|---|
| `POST /api/knowledge/search` | `{"query": "...", "top_k": 5, "categories": ["sop"]}` (`categories` optional) → the `top_k` best chunks (hybrid, IIAPP-4), best first, from the **active** embedding configuration only. Each result has its `evidence_id` (`EV-DOC-<document>#c<chunk>`), document, `section` or `page`, text, `score` (cosine), `keyword_coverage`, whether it is `relevant`, and `rerank_score` when re-ranked. The response also says how it searched (`retrieval`, e.g. `"hybrid"`) and the `queries` used |
| `POST /api/knowledge/ask` | `{"question": "...", "categories": [...]}` → an answer written **only** from the relevant chunks, citing them as `[EV-DOC-3#c2]`, plus `citations` (document, page or heading, text), `invalid_citations`, `sources` (what the model was shown), the `search` behind it and `guardrails` (instructions removed from passages, unredacted data removed from the answer). A question that tries to instruct the AI is refused with **422** and the reason (IIAPP-8); over `AI_RATE_LIMIT_PER_MINUTE`, **429** |

- **Relevance:** a chunk is used only if its score is at least `RAG_MIN_SCORE`
  (default 0.08) **and** it contains at least `RAG_MIN_KEYWORD_COVERAGE`
  (default 0.6) of the question's content words. If no chunk passes, the answer
  is *"Insufficient evidence in the knowledge base"* and the LLM is not called,
  so it can't guess. The defaults suit the keyword-level mock embedder; with a
  real model (Ollama + `nomic-embed-text`) set `RAG_MIN_KEYWORD_COVERAGE=0` and
  raise `RAG_MIN_SCORE` (start near 0.5, and check the scores `/search` shows).
- **`status` of an answer:** `answered` (at least one valid citation),
  `unsupported` (the model cited none of the passages it was shown: kept, with a
  warning), `insufficient_evidence` or `reindexing`.
- **Safety:** the question is redacted before it is embedded or sent; the chunks
  are already redacted. Chunks go to the model inside `<source>` blocks as
  untrusted data (prompt `kb_answer_v1`). Citations are checked like in
  investigations: only IDs of passages the model was shown count.
- **Re-indexing:** while new embedding settings wait for a rebuild, searches keep
  using the active index, embedding the question with its own (old) embedder. If
  that embedder can't be reached, both endpoints answer `reindexing` instead of
  mixing vectors from different configurations.
- **Mock LLM:** with the default `LLM_PROVIDER=mock` the answer is extractive: it
  quotes the start of the top passages, each with its citation.
- Embedding the question and each answer are rows in `llm_calls` (purposes
  `knowledge_query`, `knowledge_answer`); each question is an audit event
  (`knowledge.asked`, redacted question and outcome).

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/knowledge/ask -H "Content-Type: application/json" -d '{\"question\": \"How do I renew the TLS certificate of the API gateway?\"}'
```

### Similar past incidents and validated resolutions (OPS-41)

| Endpoint | What it does |
|---|---|
| `GET /api/incidents/{id}/similar?top_k=5` | The past incidents most like this one, best first (never itself). Each has its `evidence_id` (`EV-INC-10011`), `key`, title, status, `score`, `similarity`, `resolution_boost`, `has_validated_resolution` with a short redacted `resolution_summary`, and its `confirmed_root_cause`. The response also shows the incident's redacted `profile` that was compared |
| `GET /api/evidence/EV-INC-10011` | `kind: "incident"` and the `incident_id` behind the ID |

- **What is compared:** each incident has one *profile*: its title, system,
  description, top 5 error templates, **confirmed** root cause and
  **validated** resolution, redacted. Not its code, status, priority or dates.
  The profile is embedded (without labels and filler words) into
  `knowledge_chunks` (`source_type = incident`) with the current embedding
  configuration; searches use the **active** one only.
- **Ranking:** `score = similarity + SIMILAR_INCIDENTS_RESOLUTION_BOOST` (default
  0.05) for an incident with a validated resolution, so a past incident that says
  how it was fixed comes first among about equally similar ones. Incidents below
  `SIMILAR_INCIDENTS_MIN_SCORE` (default 0.05) are left out. There is no keyword
  check here: two incidents with the same cause are often described in different
  words. With a real embedding model, raise the minimum score (start near 0.5).
- **What the UI shows:** the list keeps the `score` order, but the text shows the
  similarity (0–1) and names the bonus apart, e.g. "similarity 0.98 · +0.05
  validated resolution", so no score above 1 is ever shown (OPS-60). An
  investigation's stored retrieval keeps only `score`, so there it is clamped to
  1.00 and marked "includes a bonus for a validated resolution".
- **Kept up to date:** creating an incident, changing its title, description,
  system, category or window, a parsed log upload, confirming (or un-confirming) a
  root cause and saving the validated resolution each queue a small
  `embed_incident` job (at most one waiting per incident). It only calls the
  embedding provider when the profile's hash changed.
  `SIMILAR_INCIDENTS_AUTO_EMBED=false` turns that off.
- **Backfill** (incidents from before OPS-41, or after seeding):

  ```powershell
  cd backend
  uv run python -m app.scripts.seed              # also adds 6 past incidents' confirmed causes and resolutions
  uv run python -m app.scripts.embed_incidents   # safe to run again: unchanged profiles are skipped
  ```

```powershell
curl.exe http://127.0.0.1:8000/api/incidents/15/similar   # INC-10025 (POS timeouts) -> INC-10011 first
```

### Re-embedding after changing the embedding settings (OPS-43)

Vectors from different models (or chunk sizes) can't be compared, so a change
to `EMBEDDING_PROVIDER`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`,
`EMBEDDING_MODEL_VERSION`, `EMBEDDING_DIMENSION`, `CHUNK_SIZE_CHARS` or
`CHUNK_OVERLAP_CHARS` needs a rebuilt index. Nothing starts by itself: the API
and the worker log a **warning** at startup when the settings no longer match
the active index, and you start the rebuild yourself.

```powershell
cd backend
uv run python -m app.scripts.reembed                 # status: is a rebuild needed?
uv run python -m app.scripts.reembed --start         # rebuild now (progress per step)
uv run python -m app.scripts.reembed --cleanup       # afterwards: drop the old vectors
```

- **No gap.** Searches (knowledge search, `/ask`, similar incidents,
  investigations) keep using the old **active** index until the new one is
  complete. Then one transaction switches: the new configuration becomes
  `active`, the old one `retired`.
- **Nothing added meanwhile is lost.** During the rebuild, new uploads and
  changed incidents are embedded into **both** indexes, and the last step checks
  that the new index has everything the old one has before it switches.
- **Resumable.** If the embedding provider fails, the job fails and the old
  index keeps answering. Run `--start` again (or retry the job): finished
  documents and incidents are skipped.
- Documents are re-chunked from their stored **redacted** text, never from the
  raw files. Incident profiles are rebuilt from the current data.
- `--start --queue` only queues the job for the worker. `--cleanup` refuses the
  active configuration; `--cleanup --config-id 3` cleans up only that one.
  Switching back to an older configuration rebuilds it from scratch.

| Endpoint | What it does |
|---|---|
| `GET /api/knowledge/reembed` | `rebuild_needed`, a readable `message`, the `active` configuration and the settings' `target`, every configuration with its chunk counts, and the latest re-embedding `job` with its steps |
| `POST /api/knowledge/reembed` | Queue the re-embedding job (202, the job; follow it with `GET /api/jobs/{id}`). Returns the running one if there is one; 409 if the index already matches the settings |

### The Knowledge page (OPS-44)

Open <http://localhost:8080/knowledge> in Docker, <http://localhost:5173/knowledge> with the dev server (or **Knowledge** in the top bar):

- **Ask:** a question answered only from the knowledge base. Citation markers
  become numbered buttons ([1], [2]…) that open the cited passage (document,
  page or heading, redacted text) in the same panel the investigation report
  uses. The answer is shown as plain text, never as HTML. "Not enough
  evidence" is shown plainly when nothing relevant was found (the model isn't
  called), and an answer that cites none of its passages gets an
  **Unsupported** warning.
- **Search:** the closest passages, best first, with score and keyword
  coverage; passages under the relevance thresholds are marked *weak match*.
- **Documents:** upload (file, optional title, category) with a progress bar;
  the document then opens and its ingestion steps update every second until
  it's ready. The list shows status, embedded chunks and the embedding model.
- **Search index:** which model searches use, the re-embedding status and a
  **Rebuild index** button (with a confirmation; only enabled when the
  settings changed).

The incident page's Overview also shows **Similar incidents** (OPS-41): link,
score, a *Validated resolution* badge, the confirmed root cause and the
resolution summary.

## Incident Intelligence's MCP server (AI clients, read-only)

OPS-68, [ADR 0015](decisions/0015-mcp-client-and-server.md). AI clients such as Claude Code read Incident Intelligence through the Model Context Protocol.

| Tool | Arguments | Returns |
|---|---|---|
| `search_incidents` | `query`, `status` (list), `priority` (list), `limit` (≤ 50) | `total` and short incident records with their `ref` |
| `get_incident` | `ref` (`INC-10025`, or the numeric id) | details, top 10 error groups (with sample `EV-LOG` IDs), the timeline, the latest report (summary, findings, suspected causes, missing evidence, checks), root causes with their review status, the validated resolution |
| `search_knowledge` | `query`, `limit` (≤ 10) | relevant passages with `EV-DOC` IDs, or `insufficient_evidence` |
| `evidence` | `evidence_id` | the log line, error group, marker or document passage behind it |

- **Read-only:**
  - every tool is annotated read-only, and there are no write tools;
  - `McpReadService` only reads. It doesn't even use `InvestigationService.get`, because that answers expired questions (OPS-64), which is a write.
- **Redacted:** each answer goes through the redactor as a whole, so `<EMAIL_1>` means the same person throughout one answer.
- **No model calls:** the knowledge search only embeds the query; asking for an answer isn't offered.
- **Audited:** `mcp.tool_called` (entity `mcp_tool`) with the arguments. The actor is the token's owner over HTTP, or `MCP_SERVER_ACTOR` (default `mcp-client`) over stdio and with sign-in off. Failed calls (an unknown incident, a bad filter) return the error message to the client and aren't audited.
- **Run it:**
  - Docker: the `mcp` service, `http://localhost:8001/mcp`;
  - locally over stdio: `uv run python -m app.mcp.server`;
  - over HTTP: `uv run python -m app.mcp.server --http`.
- **Check it:** `python -m app.scripts.mcp_check [--url URL] [--call TOOL '{json}']` lists the tools and calls one. It sends the token in `INCIDENT_INTEL_TOKEN`, if set.
- **Security:**
  - Over HTTP with sign-in on, every request needs a personal API token (OPS-88): `Authorization: Bearer opk_...`, else **401**. Any role may use it (the tools only read).
  - Over stdio there is no token: whoever can start the process already has the database settings.
  - The port is published on 127.0.0.1 only, and the server checks the `Host` header against localhost plus `MCP_SERVER_ALLOWED_HOSTS` (DNS-rebinding protection).

## External tools: Incident Intelligence as an MCP client (OPS-70)

Incident Intelligence can call tools on other MCP servers (monitoring, deployments, …),
under its own permission rules ([ADR 0015](decisions/0015-mcp-client-and-server.md)).

- **Configured, not discovered:** `MCP_SERVERS` (JSON) lists each server's
  `name`, `url` (streamable HTTP) or `command` (stdio), and its tools under
  `read_tools` and `write_tools`. Docker Compose configures the mock
  monitoring server (`mcp-monitoring`, OPS-69). Empty by default.
- **Permissions:** a tool that isn't listed is **not allowed**, whatever the
  server offers. Read tools may be called. Write tools are refused unless
  they run for an approved pending action (OPS-72, see "External MCP write
  tools" under Pending actions). A tool listed as read
  whose server annotates it `readOnlyHint: false` is treated as a write tool
  (the stricter label wins); the server's hint can take access away, never
  grant it.
- **Every call is recorded** in `mcp_tool_calls`: refused and failed ones
  too, with redacted arguments, status, duration and the answer (redacted,
  then shortened to `MCP_RESULT_MAX_CHARS`). Each row is evidence
  `EV-TOOL-<id>`, and each call is audited (`mcp.external_tool_called`).
- **Untrusted:** tool answers and descriptions are data, never instructions.
  Descriptions are shown to engineers as plain text only.
- **System status** shows each server (connected or unreachable), its tools
  and what Incident Intelligence allows for each.

| Method | Path | What it does |
|---|---|---|
| GET | `/api/mcp/servers` | Each configured server: reachable, its tools, `access` (`read`, `write`, `not_allowed`) and any warning |
| POST | `/api/mcp/calls` | `{server, tool, arguments}`: call a **read** tool (an engineer's check). 403 for anything else (recorded as refused), 404 for an unknown server. A server that is down gives `status: "failed"` |
| GET | `/api/mcp/calls?limit=20` | The latest calls, newest first |
| GET | `/api/mcp/calls/{id}` | One call |

Settings: `MCP_SERVERS`, `MCP_CALL_TIMEOUT_SECONDS` (default 15),
`MCP_RESULT_MAX_CHARS` (default 6000).

### In investigations (OPS-71)

- **A new step, `external_tools`,** runs after the retrieval steps. It calls
  each server's `investigation_calls` (read tools only, checked at startup),
  with the incident's values filled into the arguments: `{affected_system}`,
  `{started_at}` (or the detection or creation time), `{incident_ref}`.
  Incident Intelligence's code builds the calls; the model never chooses tools or
  arguments.
- **Never fatal.** No servers set up (the default), or
  `INVESTIGATION_EXTERNAL_TOOLS=false`: the step is skipped. A server that
  doesn't answer: its call is recorded as failed, its other calls aren't
  tried, and the report is written without them.
- **Evidence.** Successful answers go inside `<evidence>` as one block of
  `<tool_result id="EV-TOOL-…">` fences, marked as untrusted data. Any
  `tool_result` tag inside an answer is removed. They take at most
  `INVESTIGATION_TOOLS_SHARE` (default 0.25) of `EVIDENCE_SUMMARY_MAX_CHARS`;
  what doesn't fit is left out and listed. Only the block's own `EV-TOOL` IDs
  are citable. An `EV-TOOL` citation the model wasn't shown is rejected
  ("not one of the tool results the model was shown"). The second pass keeps
  the tool results.
- **Recorded.** Each call is a row in `mcp_tool_calls` linked to the
  investigation (actor `incident-intelligence-ai`), audited. `GET /api/investigations/…`
  returns `tool_calls` and `tool_evidence` (`in_pack`, `left_out`, the
  budget). `GET /api/evidence/EV-TOOL-<id>` returns `kind: "tool_result"`
  with the call.
- **UI.** A cited `EV-TOOL` shows as "monitoring · recent_deployments" and
  opens the answer (plain text, pretty-printed JSON). The report has an
  "External tools" section listing every call, its status and whether the AI
  saw it.
