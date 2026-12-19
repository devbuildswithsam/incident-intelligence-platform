# 0016. Integrations: REST adapters behind one interface, mocks first

- **Status:** accepted (option A). Chosen by Claude under the owner's P7 go-ahead on 2026-12-05; the owner reviews it.
- **Date:** 2026-12-05
- **Story:** OPS-74 (epic OPS-49, P7). Builds on ADR 0015 (MCP), the
  `ApprovedAction` rule (OPS-31) and the evidence and citation rules (ADR 0008).

## Context

P7 connects Incident Intelligence to **real systems** (spec Module 5, Module 7 and
section B, epic OPS-49):

- **Jira:** read past bugs and defects related to an incident; create a defect
  once an engineer approves it.
- **Grafana:** read metrics, annotations (deployments, changes) and alerts
  around an incident; a firing alert can open an incident (webhook or polling).
- **CRM:** read customer and order context. The owner chose **HubSpot's free
  CRM** as the real one; a **mock CRM** is required anyway.

P7 is done when Jira and Grafana work end to end when configured, and the app
still runs fully on mocks when they aren't.

**What we have.**

- P6's MCP client: a call log (`mcp_tool_calls`) where every call is recorded
  and audited with redacted arguments and answers, a citable evidence ID
  (`EV-TOOL-<id>`), the investigation step `external_tools`, and the UI panel
  that opens a cited result.
- The `ApprovedAction` rule: executors accept nothing else, and only an
  approved pending action can make one.
- HTTP calls to LLM and embedding providers use the standard library
  (`urllib`), with timeouts and no extra dependency.

**The spec's rules.** Module 7 asks for modular, configurable adapters with a
common interface, read-only first, with writes only for an approved action,
plus webhooks and scheduled polling, and mock integrations for users without
accounts. Section B: if an integration isn't configured or fails, manual
upload and mock modes must still work, and retrieval stays limited to the
relevant system and time window.

## Options

### A. REST adapters inside Incident Intelligence, one interface per kind of system (chosen)

For each kind (issue tracker, monitoring, CRM) a small **interface**, with:

- a **mock** adapter (fictional data, no account);
- one **real** adapter for each product (Jira Cloud, Grafana, HubSpot), calling
  the product's REST API with `urllib`.

*For:*
- Simple and explicit; every request is in our code and testable with a fake
  transport.
- No extra containers (the machine has little RAM).
- Matches the spec's wording.
- Adding a connector means writing one class that implements an interface.

*Against:*
- We write each product's API calls ourselves (a few endpoints each).

### B. Each vendor's MCP server, through P6's MCP client

Run Grafana's MCP server and Atlassian's remote MCP server, and list their
tools in `MCP_SERVERS`.

*For:* little new code; P6's permission rules apply as they are.

*Against:*
- One more container per system.
- Atlassian's remote server needs OAuth in a browser, which is awkward for a
  self-hosted app.
- Tool names and answers change with vendor releases.
- Writes would be MCP write tools, whose arguments are harder to check than
  our typed payloads (a `jira_defect` already has a schema).
- Webhooks and polling aren't MCP concepts.

### C. One generic "configurable REST connector"

The URL, method and field mapping of every call live in settings.

*For:* new systems without code.

*Against:*
- Authentication, paging and error formats differ per product.
- A YAML mini-language is harder to test and to secure than code.
- It doesn't fit write payloads.

## Decision

**Option A.** P6's MCP client stays the generic path for anything else that
offers an MCP server (option B remains possible per system). The rules:

### 1. One mode per system: `off`, `mock` or `real`

- `JIRA_ADAPTER`, `GRAFANA_ADAPTER` and `CRM_ADAPTER` each take `off`, `mock`
  or `real`. The default is **`off`**: tests, the evaluation and a bare
  `uvicorn` run behave exactly as in v0.3.0.
- Docker Compose sets **`mock`**, so the demo has Jira, Grafana and CRM data
  without any account. This mirrors P6, where Compose configures the mock
  monitoring server.
- `real` needs that system's settings (URL and credentials). Missing ones are
  reported on **System status** ("not configured"), never guessed. The app
  still starts, and that system is treated as `off`.

### 2. Reads: recorded, redacted, cited like P6's tool results

- An adapter read is an **external call**, recorded in the same call log as
  MCP calls. A new column, `transport` (`mcp` or `rest`), tells them apart;
  `server` holds the system's name (`jira`, `grafana`, `crm`) and `tool` the
  operation (`search_issues`, `query_metrics`, …).
- The table keeps its name, `mcp_tool_calls`, to avoid a risky rename; the
  docs explain it.
- The same rules as P6 apply:
  - arguments and answers are **redacted**, then shortened;
  - every call, failed ones too, is **audited**;
  - answers are **untrusted data**.
- Results are citable as **`EV-TOOL-<id>`**, so the investigation step, the
  citation check, the evidence panel and the evaluation metrics work
  unchanged. A citation is a "result from another system", whether it came
  through MCP or REST.
- The integration names `jira`, `grafana` and `crm` are reserved: an
  `MCP_SERVERS` entry can't use them.
- **Incident Intelligence's code chooses each read** (system, time window, project), as in
  OPS-71. The model never picks systems or arguments.
- Reads are limited to what's relevant:
  - Jira only searches the projects in `JIRA_PROJECTS`;
  - Grafana only the incident's window;
  - the CRM only the references found on the incident.

### 3. Writes: only through `ApprovedAction`, no other path

- With `JIRA_ADAPTER=real`, an approved `jira_defect` action is run by a
  **Jira executor**, chosen by `get_executor` instead of the mock. It creates
  the issue in `JIRA_DEFECT_PROJECT`, which must also be in `JIRA_PROJECTS`.
  The result keeps the issue key and link.
- Grafana and the CRM are **read-only** in P7.
- A test reads the code to check that only the executor's `execute` sends a
  write request, as in OPS-72.

### 4. Credentials

- Only in `.env` (never committed), as `SecretStr` settings: `JIRA_API_TOKEN`,
  `GRAFANA_TOKEN`, `HUBSPOT_TOKEN`, `GRAFANA_WEBHOOK_SECRET`.
- They are never logged or returned by the API (System status shows "set" or
  "not set"), and never put in URLs.
- Least privilege:
  - a Jira token for an account that can only see the test project;
  - a Grafana *Viewer* service account;
  - a HubSpot private app with read scopes only.

### 5. CRM data: minimised before it is stored or shown to the model

- The adapter returns only fields on an **allowlist** (`CRM_FIELDS`). The
  default allowlist has no names, emails or phone numbers: a customer
  reference, segment, order status, amount band and dates.
- Whatever passes the allowlist is still redacted like any other external
  answer before it is stored or reaches the model.
- Lookups use references found on the incident (an order or customer ID).
  There is no free-text customer search.

### 6. Triggers: webhook first, polling as a fallback

- `POST /api/integrations/grafana/webhook` accepts Grafana alert
  notifications. It checks a shared secret header against
  `GRAFANA_WEBHOOK_SECRET` (without it the endpoint is off), and creates or
  updates an incident, keyed by the alert's fingerprint so repeats don't
  create duplicates. Every change is audited.
- Optional polling of Grafana's alerts runs on the existing job runner. It is
  off by default.

### 7. HTTP

- The standard library (`urllib.request`) with a timeout
  (`INTEGRATION_TIMEOUT_SECONDS`), JSON in and out, and one small shared
  helper.
- Tests pass a fake transport, so no test talks to a real system and no new
  dependency is added.

### 8. Test systems (all free)

| System | Where we test | Who sets it up |
|---|---|---|
| Jira | A separate project in the owner's Atlassian site (e.g. `OPSDEMO`), never the OPS backlog | The owner creates the project and an API token |
| Grafana | Grafana OSS in Docker (`--profile grafana`), with fictional metrics read from Postgres, deployment annotations and alert rules | Nobody: provisioned and seeded by scripts |
| CRM | The mock CRM by default; HubSpot's free CRM for `real`, filled with **fictional** records by a seed script the owner runs | The owner creates a free account and a read-only private app |

### Baseline

P7 is compared with P6's final runs (see `docs/evaluation.md`, "P7
baseline"). With every integration `off`, the evaluation must give exactly
the same numbers.

## Consequences

- One more column on the call log, and three small adapter packages (`jira`,
  `grafana`, `crm`), each with a mock and a real adapter.
- The investigation's `external_tools` step also asks the configured
  integrations; with all of them `off` it behaves as in v0.3.0.
- Real end-to-end checks against Jira and HubSpot need the owner's accounts
  and tokens. Automated tests use fake transports and the mocks.
- ServiceNow and Dynatrace are not built in P7. The same interfaces take them
  later (an ITSM adapter, a second monitoring adapter).

## Learning notes

- **Adapter pattern:** the investigation asks "give me the deployments around
  10:30 for this service" without knowing whether a mock, Grafana or
  something else answers. Swapping the answerer doesn't touch the
  investigation.
- **Least privilege:** give each token only what Incident Intelligence needs: read-only
  where possible, and one test project for Jira writes.
