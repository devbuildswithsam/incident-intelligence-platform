# Local development

How to run the backend and frontend outside Docker, for development, and how to
run the tests. To simply run the app, use Docker Compose (see the
[README](../README.md#quick-start)).

## Backend (local development)

Requires [uv](https://docs.astral.sh/uv/) (`winget install --id=astral-sh.uv -e`
on Windows). uv downloads Python 3.12 and creates the virtual environment
(`backend/.venv`) for you. You don't need to activate it, because `uv run`
always uses it.

The database runs in Docker (requires Docker Desktop):

```powershell
docker compose up -d db qdrant            # start PostgreSQL 16 and Qdrant (from the repo root)
docker compose ps                         # wait until both show "healthy"
```

Then the backend:

```powershell
cd backend
uv sync                                   # create .venv and install dependencies
uv run alembic upgrade head               # create/update the database schema
uv run python -m app.scripts.reindex      # once after upgrading to IIAPP-3: vectors into Qdrant
uv run uvicorn app.main:app --reload      # start the API on http://127.0.0.1:8000
uv run python -m app.jobs.worker          # in a second terminal: runs background jobs
```

The **worker** runs background jobs: log parsing, AI investigations, document
ingestion and (re-)embedding. Without it, uploaded files stay "uploaded" (not parsed). Docker
Compose starts it as the `worker` service. See
[ADR 0009](decisions/0009-postgres-backed-background-jobs.md).

- Health check: <http://127.0.0.1:8000/api/health> returns
  `{"status": "ok", "version": "1.0.0", "database": "ok"}`. If the database is
  down, you get `"status": "degraded", "database": "unavailable"` (still HTTP 200).
- Interactive API docs: <http://127.0.0.1:8000/docs>
- Stop the database with `docker compose stop db` (data is kept), or delete
  everything with `docker compose down -v`.
- Database migrations: see [`backend/alembic/README`](../backend/alembic/README).

Tests:

```powershell
cd backend
uv run pytest                             # all tests
uv run ruff check .; uv run ruff format --check .
```

- Tests use a **separate database**, `incident_intel_test`, on the same Postgres.
  It's created and migrated automatically, and each test's changes are rolled
  back, so your dev data is never touched.
- The real-database tests are skipped when no database is running. In CI they
  always run (`REQUIRE_DB=1`).

**Audit log:** every change is recorded in `audit_events`, which is
append-only. A database trigger rejects `UPDATE`, `DELETE` and `TRUNCATE`
([ADR 0004](decisions/0004-audit-log-from-day-one.md)). To try things by
hand in `psql`, wrap them in `BEGIN; ... ROLLBACK;` so no test rows stay behind.

**Sign-in (OPS-85, OPS-87):** on by default. Create your first user once:

```powershell
uv run python -m app.scripts.users create you@example.com --role admin
```

Then sign in at <http://localhost:5173>. To work without signing in, set
`AUTH_ENABLED=false` in `.env` and restart the backend.

Backend tests run with sign-in off (`tests/conftest.py` sets
`AUTH_ENABLED=false`); `tests/test_auth.py` and `tests/test_roles.py` switch
it on. Frontend tests start with sign-in off too; pass
`me: signedInAs('viewer')` (from `src/test/render.tsx`) to
`renderWithProviders` to test as a role.

**API tokens (OPS-88):** for curl, scripts or an MCP client, create a token
on the Account page and send it as `Authorization: Bearer opk_...`.
`app.scripts.mcp_check` reads it from `INCIDENT_INTEL_TOKEN`. Keep tokens out of
files you commit, and revoke the ones you no longer use. A route that
must be reachable without signing in needs `@public` (`app/api/security.py`)
and an entry in that test's `PUBLIC` list.

**Logs, request IDs and metrics (OPS-91):** every log line shows the request
ID in brackets (`INFO [3f9c2a1b7d0e4c55] app.requests: GET /api/incidents 200 12ms`);
set `LOG_FORMAT=json` to see what a log collector would get. With sign-in
off, <http://localhost:8000/api/metrics> shows the Prometheus metrics. An
`X-Request-ID` header you send is kept, which helps when you follow one
request through the logs.

**Performance (OPS-92):** before and after a change that could make a path
slower, run the benchmark on an empty database of its own:
`python -m app.scripts.benchmark --scale 0.1` for a quick look, or the full
size. The steps are in [performance](performance.md).


## Frontend (local development)

Requires Node.js 22.22+. Start the database and backend first (see above), then
in a second terminal:

```powershell
cd frontend
npm install                               # first time only
npm run dev                               # http://localhost:5173
```

Pages:
- **Incidents** (`/incidents`): search, filters (status, priority, category,
  environment), sort and pages. They live in the URL, so reload and back keep
  your view. Load the sample data first (`uv run python -m app.scripts.seed`).
- **New incident** (`/incidents/new`) and **Edit** (`/incidents/:id/edit`):
  forms that check the rules as you type and show the backend's errors next to
  the field. Editing sends only the fields you changed.
- **Incident detail** (`/incidents/:id`): all fields, a status control and the
  audit history (who changed what, before → after). The open tab is in the URL
  (`?tab=logs`). `?tab=investigations` opens the AI investigations.
- **Logs tab** (`/incidents/:id?tab=logs`):
  - **Upload** a `.log`, `.txt`, `.json` or `.jsonl` file, with a progress bar.
    Wrong types and empty files are refused at once; the backend's messages
    (too large, duplicate, not text) are shown as they are.
  - **Files:** format, entry count, size, a parse error if any, **View** and **Download**.
  - **Entries:** 100 per page with line numbers. Filter by level, service, host,
    time range (your local time) and keyword. Filters live in the URL.
  - **Error groups:** spikes first, with counts and first/last seen.
    **Sample 1, 2, …** open that line.
  - **Timeline:** incident times, changes found in the logs, when errors started
    and stopped. Each `file:line` button opens that line.
  - **Evidence links:** `/incidents/7?tab=logs&ev=EV-LOG-12:47` opens file 12 on
    the page with line 47, scrolls to it and highlights it. Investigation reports link
    to their evidence this way. Click any line number to get its link.

- **Timeline tab** (`/incidents/:id?tab=timeline`): every event in time order. **Add
  marker** records a deployment, config change or other change (your local time); markers
  show their `EV-MRK-` ID and can be deleted (with a confirmation). Log-line buttons open
  the line in the Logs tab.

  Try it: open a sample incident (e.g. INC-10001), go to **Logs** and upload
  `sample_data/logs/INC-10001/rpt-db-02-syslog.log`. The top error group is the
  disk-full spike; **Sample 1** jumps to its first line.
- **Investigations tab** (`/incidents/:id?tab=investigations`): **Investigate**,
  live step progress, the cited report, root cause statuses, pending actions,
  feedback. See [features and API](features-and-api.md#pending-actions-nothing-is-sent-without-approval).
- **Knowledge** (`/knowledge`): ask, search, upload documents, search index
  status. See [features and API](features-and-api.md#the-knowledge-page-ops-44).
- **System status** (`/status`): API, database and overall health.

See [`frontend/README.md`](../frontend/README.md). The dev server forwards `/api/...` to the backend, so no CORS setup is
needed. Set `API_PROXY_TARGET` to point it at a different backend (default
`http://127.0.0.1:8000`).

Frontend checks (in `frontend/`):

```powershell
npm test                    # Vitest + React Testing Library
npm run lint                # oxlint
npm run format:check        # Prettier (npm run format to fix)
npm run build               # type check + production build
```

Backend checks (in `backend/`):

```powershell
uv run pytest               # run the tests
uv run ruff check .         # lint
uv run ruff format .        # auto-format (use --check to only verify)
```

The same checks run in CI on every pull request (`.github/workflows/ci.yml`),
plus a `compose` job that builds the whole stack from a clean checkout.

Settings are read from environment variables or a `.env` file (see
`.env.example` and the [configuration overview](../README.md#configuration)).
Every setting in `.env` applies both outside Docker and in Docker Compose (the
backend and worker containers get the whole file through `env_file`). In
Docker, Compose always overrides the database host, the upload and sample-data
folders, `JOB_EXECUTION` and the worker heartbeat file, so a `.env` written for
local development (with `DATABASE_URL` pointing at `127.0.0.1`) still works.

## Grafana demo (optional, OPS-78)

A local Grafana OSS with **fictional** metrics, deployment annotations, a
dashboard and one alert rule, for the Grafana integration (P7). It isn't part
of the default stack.

```powershell
docker compose --profile grafana up -d --build   # starts grafana and runs grafana-seed once
```

> **After a `git pull`, keep `--build` here.** `docker compose up --build`
> only rebuilds the default services. `grafana-seed` belongs to the
> `grafana` profile, so without `--profile grafana ... --build` (or
> `docker compose --profile grafana build`) it keeps running the seed from
> the version you first installed, and newer steps silently don't happen.

- Open <http://localhost:3000> and sign in as `admin` with
  `GRAFANA_ADMIN_PASSWORD` (default `incident-intelligence-demo`: set your own in `.env`).
  It listens on `127.0.0.1` only, and sign-up, usage reports, update checks
  and plugin downloads are off.
- **Data:** the `grafana-seed` service (`mock_servers/grafana_demo/seed.py`)
  creates the `monitoring_demo` database in the same Postgres container, with:
  - `service_metrics`, from the same fictional anomalies as the mock monitoring
    server, so the sample incidents show up, e.g. 2026-11-28 10:00 for the
    payment gateway and the POS app;
  - `deployments`;
  - a read-only role, `grafana_reader` (password `GRAFANA_DB_PASSWORD`),
    which Grafana's Postgres data source uses. No Prometheus to run.
- **Annotations:** one per fictional deployment, tagged `deployment`, shown
  on the dashboard *Incident Intelligence demo: services*.
- **Alert rule:** *High error rate*, a service above 10% over 5 minutes. The
  seed starts a **live spike** on `payment-gateway` two minutes after it runs,
  for two hours, so the alert really fires. Rerun the seed to start it again:
  `docker compose --profile grafana run --rm grafana-seed`.
- **A token for Incident Intelligence** (OPS-79):
  `docker compose --profile grafana run --rm grafana-seed --token` prints a
  new *Viewer* service-account token, once. Put it in `.env` as
  `GRAFANA_TOKEN`.
- **Alerts open incidents** (OPS-80): put a `GRAFANA_WEBHOOK_SECRET` (16+
  characters) in `.env`, restart the stack (`docker compose up -d`), and
  rerun the seed: `docker compose --profile grafana run --rm grafana-seed`.
  It adds a webhook contact point, `incident-intelligence`, and a policy route for
  `source=incident-intelligence-demo`. A few minutes later, the live spike's *High error
  rate* alert fires and opens a P1 incident for *Payment gateway* in Incident Intelligence.
  The backend log shows `POST /api/integrations/grafana/webhook ... 200`.
  - **Check the seed's last line.** It says either "the demo's alerts are
    sent to …" or "no GRAFANA_WEBHOOK_SECRET …". If it says neither, the
    `grafana-seed` image is older than v0.4.0: rebuild it with
    `docker compose --profile grafana build grafana-seed` and rerun the seed.
  - An alert that already opened an incident updates that incident while it
    is open. Close it (or wait for a different alert) to see a new one.
  - Backend outside Docker (e.g. on port 8010)? Run the seed with
    `INCIDENT_INTEL_WEBHOOK_URL=http://host.docker.internal:8010/api/integrations/grafana/webhook`,
    and start uvicorn with `--host 0.0.0.0` so the container can reach it.
- Stop it with `docker compose --profile grafana stop grafana`. Its settings
  live in the `grafana-data` volume, and the demo database in `pgdata`.

## Jira Cloud test project (optional, OPS-76, OPS-77)

Incident Intelligence can search your Jira for related past issues and, for an **approved**
`jira_defect` action, create the issue. Use a **test project**, never a real
backlog. You do every step in your own Atlassian site.

1. **A test project.** In Jira, create a project (a team-managed Kanban or
   Scrum project is fine) with a short key, for example `OPSDEMO`. Add a few
   fictional issues if you want something to find. Check that it has a
   *Bug* issue type (or note the one you want to use).
2. **An API token** for your account: <https://id.atlassian.com/manage-profile/security/api-tokens>
   → *Create API token*. It acts with your own permissions, so limit what
   Incident Intelligence sees with `JIRA_PROJECTS`.
3. **`.env`:**

   ```dotenv
   JIRA_ADAPTER=real
   JIRA_URL=https://your-site.atlassian.net
   JIRA_EMAIL=you@example.com
   JIRA_API_TOKEN=<the token>
   JIRA_PROJECTS=["OPSDEMO"]
   JIRA_DEFECT_PROJECT=OPSDEMO
   # JIRA_DEFECT_ISSUE_TYPE=Bug
   ```

   Restart (`docker compose up -d`). *System status → Integrations* should
   show `jira` as *real · ok* ("Signed in to your-site.atlassian.net; projects OPSDEMO").
4. **Check it:**
   - On an incident, press **Search Jira** in *Related Jira issues*: issues
     from `OPSDEMO` that match the affected system, before the incident.
   - In *Actions*, draft a Jira defect, **Approve**, **Send**: the issue
     appears in `OPSDEMO` with the label `incident-intelligence`, and the action links
     to it. Delete it in Jira afterwards if you like.

Only projects in `JIRA_PROJECTS` are ever searched, and only an approved action
can create an issue. A test reads the code to prove there's no other write
path.

## HubSpot free CRM (optional, OPS-82)

Incident Intelligence can read customer and order context from your own free HubSpot
account instead of the mock CRM. You do every step in your account; Incident Intelligence
never creates anything there by itself.

1. **An app for Incident Intelligence (read only).** In HubSpot, create a *private app*
   (Development → Legacy apps, or Settings → Integrations → Private apps).
   Give it these scopes only: `crm.objects.companies.read`,
   `crm.objects.deals.read`, `crm.objects.contacts.read`. Copy its access
   token.
2. **`.env`:**

   ```dotenv
   CRM_ADAPTER=real
   HUBSPOT_TOKEN=<the read-only token>
   ```

   Restart (`docker compose up -d`). *System status → Integrations* should
   show `crm` as *real · ok*: "Connected to HubSpot".
3. **Fictional records (optional).** For something to look up, run the seed
   with a **second** private app that also has
   `crm.objects.companies.write` and `crm.objects.deals.write`. Put its token
   in your shell only, not in `.env`:

   ```powershell
   cd backend
   $env:HUBSPOT_SEED_TOKEN = "<the seeding token>"
   uv run python -m mock_servers.hubspot_seed.seed           # dry run: shows the plan
   uv run python -m mock_servers.hubspot_seed.seed --apply   # creates the records
   Remove-Item Env:HUBSPOT_SEED_TOKEN
   ```

   It creates the companies `CUST-1001` to `CUST-1006` (no people, no contact
   details), the deals `ORD-5530001` to `ORD-5530008` plus three test orders,
   and links each deal to its company. Running it again creates no
   duplicates. You can delete the seeding app afterwards.
4. **Check it:** create an incident whose description mentions
   `ORD-5530001`, then click **Look up orders and customers** on its page.
   The order shows as *closedlost* with "payment gateway timeout after 30 s",
   with its customer `CUST-1004`. Run an investigation: it cites the lookups as
   `EV-TOOL-…`.

Your own records work too. An order is a deal whose `dealname` equals the
reference, and a customer is a company whose `name` does. Set
`HUBSPOT_ORDER_PROPERTY` / `HUBSPOT_CUSTOMER_PROPERTY` to use other
properties, and `CRM_ORDER_PATTERN` / `CRM_CUSTOMER_PATTERN` to match your
reference format.

