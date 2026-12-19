# Demo script

A 15-minute walk through Incident Intelligence with the sample data, **role
by role**: an engineer uploads logs and runs an AI investigation with cited
evidence; a lead confirms the root cause and approves the engineer's action;
a viewer reads; an admin manages users; a lead reads the evaluation results.
Along the way: the agents' steps, the guardrails and the knowledge base. It
works with the default **mock** providers (no key, no network).

Every step was checked against a fresh `docker compose up --build` from a
clean clone, for each role (IIAPP-10; see [the API path](#the-same-demo-through-the-api) at the end).

| Role | In this demo they… | And they can't… |
|---|---|---|
| **engineer** | upload logs, investigate, rate the report, draft and send actions (steps 1–6, 8, 9) | confirm a root cause, approve an action, see the evaluation results |
| **lead** | confirm or reject the root cause, approve the engineer's draft (steps 7, 9), read the evaluation results (step 15) | approve a draft they wrote themselves, manage users |
| **viewer** | read everything and ask the knowledge base (step 14) | change anything: no Investigate, Edit, upload or approve buttons |
| **admin** | manage users and roles (step 16) | approve their own drafts (separation of duties applies to everyone) |

> **Mock or real model?** With `LLM_PROVIDER=mock` (the default) the report is
> a clearly labelled **placeholder**: the mock cites the first evidence IDs it
> is shown and suggests a "Mock suspected cause". Everything around it (steps,
> evidence pack, retrieval, citation check, statuses, approvals) is real. With
> a real model configured ([README](../README.md#use-a-real-llm-optional)) the
> same steps give a real analysis. Where the two differ, this script says so.

## The story

**INC-10025 "POS transactions failing intermittently"** (P1, New). Card
payments at the tills time out now and then. Two log files are available: the
payment gateway's and the POS terminals'. The knowledge base holds an SOP for
the payment gateway's database connection pool, and a past incident,
**INC-10011 "Payment gateway timeouts during evening peak"**, was caused by an
exhausted connection pool and has a validated resolution. All of it is
fictional.

## 0. Set up (once)

From the repo root, with Docker running:

```powershell
Copy-Item .env.example .env          # Git Bash: cp .env.example .env
docker compose up --build -d --wait  # first build takes a few minutes
docker compose exec backend python -m app.scripts.seed
docker compose exec backend python -m app.scripts.load_documents
docker compose exec backend python -m app.scripts.embed_incidents
# Sign-in is on: one user per role (each asks for a password at a hidden prompt)
docker compose exec backend python -m app.scripts.users create admin@example.com --role admin
docker compose exec backend python -m app.scripts.users create lead@example.com --role lead
docker compose exec backend python -m app.scripts.users create engineer@example.com --role engineer
docker compose exec backend python -m app.scripts.users create viewer@example.com --role viewer
```

What you should see:

- `seed`: `created 15, skipped 0` and "Added the confirmed root cause and
  validated resolution of 6 past incident(s)".
- `load_documents`: `uploaded 4`. The worker ingests them in a few seconds.
- `embed_incidents`: `embedded 15`.

Open <http://localhost:8080> and **sign in as the engineer**. The top bar shows
your name and role. Keep a private window (or a second browser) for the
**lead**, so you can switch between them.

## 1. The incident list

1. The **Incidents** page lists the 15 sample incidents. Filter by priority
   **P1**, or search for `POS`.
2. Open **INC-10025**.

*Say:* incidents, search and filters live in the URL; every change is audited.

## 2. Overview and similar incidents

On the **Overview** tab:

- the incident's fields and a status control
- **Similar incidents**: **INC-10011** comes first (score about 0.2; it rises
  to about 0.3 once the logs are uploaded and the profile includes the errors) with a
  *Validated resolution* badge, its confirmed root cause "Payment gateway
  database connection pool exhausted" and the resolution summary.
  INC-10015 and INC-10004 follow far behind.
- **History**: so far only "incident created" by `seed`.

*Say:* the similarity comes from a redacted profile of each incident (title,
system, description, top errors, confirmed cause, resolution), embedded and
stored in Qdrant.

## 3. Upload the logs

On the **Logs** tab, upload both files from `sample_data/logs/INC-10025/`:

- `payment-gateway.log` (text format, Java-style, with stack traces)
- `pos-terminals.jsonl` (JSON lines)

Each shows *Parsing…* and then **parsed** with its format (`text`, `jsonl`)
and entry count (253 and 240).

Then show:

- **Error groups:** two spikes on top: "Authorisation `<ID>` timed out after
  `<ID>` waiting for a free acquirer connection" (50 times, in `payment-gateway.log`)
  and "Card transaction timed out after `<ID>`" (40 times, POS).
  **Sample 1** jumps to the exact line, highlighted.
- **Entries:** filter by level `ERROR` or search for `timed out`.
- Click a line number: the URL now holds its evidence link
  (`?tab=logs&ev=EV-LOG-…`).

*Say:* thousands of lines become a short list of distinct problems; every
line keeps its file and line number, so it can always be cited.

## 4. Timeline and evidence

On the **Timeline** tab: the incident's times, when each error first appeared,
the spikes, and changes found in the logs. Optionally **Add a marker** (for
example the payment gateway v2.4 deployment the description mentions, at 09:58 UTC on 28 November 2026) to show that engineers can
add changes the logs don't show; it gets its own `EV-MRK-` ID.

*Say:* this timeline, the top error groups and their sample lines, all
**redacted**, form the evidence pack the AI gets. Emails, card numbers and
tokens in the logs become `<EMAIL_1>`, `<CARD_1>`, …

## 5. Investigate (engineer)

On the **Investigations** tab press **Investigate**. The twelve steps tick by
in a few seconds:

| Step | Message (mock) |
|---|---|
| collect | 2 parsed log file(s) of 2, 0 timeline marker(s) |
| check_evidence | Evidence: enough. 2 parsed log file(s), … error group(s), … No gaps found. |
| ask_engineer | *skipped*: the evidence check found no gaps to ask about |
| search_knowledge | Found 2 passage(s): `EV-DOC-1#c4`, `EV-DOC-1#c1` (the payment gateway pool SOP) |
| similar_incidents | Found 1 similar incident(s): INC-10011 |
| external_tools | 3 of 3 external tool call(s) answered: monitoring/recent_deployments, monitoring/open_alerts, monitoring/service_metrics (P6; Docker Compose configures the mock monitoring server) |
| preprocess | Redacted evidence summary: about 5,800 characters, 8 error group(s); reference material: 3 items |
| analyse | mock / mock-rca-1 answered |
| validate | Valid RCA report … 12 of 12 citations valid |
| refine_retrieve, refine_analyse | *skipped*: the first report is well supported (citation score 100%, 0 unsupported claim(s)) |
| report | Report saved with prompt rca_v2 … 1 suspected root cause(s) added |

**Optional, the adaptive path (P5):** create an empty incident and press
**Investigate**. The evidence check finds nothing to analyse, so eight steps
show as *skipped* with the reason, no model is called, and the report lists
what to upload. There is no "Draft" button: there is nothing to draft from
([screenshot 18](screenshots/18-insufficient-evidence.png)).

**Optional, a question (P5):** create an incident and upload only
`evaluation/scenarios/16-missing-upstream-logs/logs/edge-proxy.log`, then
press **Investigate**. The investigation stops at **Waiting for you**: "No logs
from order-api … Upload what's missing, or continue without it." Press
**Continue without it** (or upload an `order-api.log` and press "I've uploaded
more"), and it carries on. The report's **Evidence check** lists the gap.
The answer is in the History. Restarting the containers while it waits
changes nothing ([screenshots 16 and 17](screenshots/README.md)).

The mock model always cites what it was shown, so it never triggers the
**second pass** (OPS-63). With a real model, a report with unsupported claims
shows a **Second pass** section listing both attempts and their citation
scores. The tests script one: `uv run pytest tests/test_second_pass_investigation.py`.

## 6. Review the report and its citations

- **Summary, findings, suspected causes, missing evidence, recommended
  checks.** With the mock the summary says plainly that no model was called.
- **Citations are links.** Click one of each kind:
  - `EV-LOG-…` opens the log line in the Logs tab,
  - `EV-GRP-…` opens the error group's first sample line,
  - `EV-DOC-1#c4` opens the SOP passage the model was shown (redacted text),
  - `EV-INC-10011` opens the past incident.
- **Similar incidents and knowledge** lists what retrieval found and what went
  into the pack.
- Point out the **citation score** and that claims without a valid citation
  would be marked **Unsupported** (shown, not hidden).

*Say:* the citation check only accepts IDs that were in the pack the model was
shown: a made-up or copied ID is struck through.

## 7. The lead decides

As the **engineer**, the suspected cause has no **Change status** control: an
engineer can't confirm or reject causes. **Sign in as the lead** and open the
same investigation. Under **Suspected causes**, use **Change status**:

- **Mock:** move "Mock suspected cause" to **Rejected** with a note such as
  "Placeholder from the mock provider". Show that *Rejected* and *Confirmed*
  refuse to save without a note.
- **Real model:** if the cause is the exhausted connection pool, move it to
  **Confirmed** with a note ("Pool at 20/20 in the gateway logs, same as
  INC-10011").

*Say:* the AI can only ever create **Suspected** causes. Only a lead (or an
admin) changes the status, and every change is audited with the note.

## 8. Feedback and the validated resolution

1. Under the report, rate it (**Useful / Partly / Not useful**), add a comment
   and **Send feedback**. The **Feedback by prompt version** table updates.
2. On the **Overview** tab, under **Validated resolution**, write what fixed
   it, for example "Raised the gateway's DB connection pool from 20 to 50 and
   restarted the gateway pods", and **Save resolution**. With a real model, link
   it to the confirmed root cause (only confirmed causes can be linked).

*Say:* validated resolutions make this incident findable for the next similar
one.

## 9. Approve a pending action

As the **engineer**, back on the **Investigations** tab, press **Draft a work
note and a defect**:

1. Two drafts appear: a **work note** and a **Jira defect**. Edit one.
2. There is no **Send** button on a draft, and no **Approve** button for the
   engineer: nothing can be sent before someone else approves it.
3. **As the lead**, **Approve** the work note and **Reject** the defect with a note.
4. **As the engineer**, press **Send** on the approved work note. The mock
   executor answers with a reference like `MOCK-WN-1` ("nothing was sent").

**Separation of duties:** as the lead, draft an action yourself (the same
button). There is no **Approve** on your own draft; the API refuses it too
(`403`, audited as `permission.denied`). Another lead or an admin must approve it.

*Say:* every external write goes through an approved pending action, approved
by someone other than the person who drafted it.

## 10. The audit trail

On the **Overview** tab, **History** now lists everything in order: logs
uploaded and parsed, investigation started, root cause created and its status
change, feedback, resolution saved, actions drafted, approved, executed and
rejected, each with who and when.

## 11. Ask the knowledge base

Open **Knowledge** in the top bar (<http://localhost:8080/knowledge>):

1. Ask *"How do I renew the TLS certificate of the API gateway?"* The answer
   cites passages from **SOP-NET-04** as numbered buttons; each opens the
   passage. (Mock: an extractive answer quoting the passages.)
2. Ask *"What is the capital of France?"* The answer is **"Insufficient
   evidence in the knowledge base"**: no passage is relevant, so the model is
   not asked and can't guess.
3. Show **Documents** (4 sample documents, *ready*, chunk counts, embedding
   model) and **Search index** (the active configuration; **Rebuild index** is
   disabled because the settings match).

## 12. External tools through MCP (P6)

All of it uses the **mock monitoring server** (`mcp-monitoring`), with
fictional services, deployments, metrics and alerts.

1. **System status** (top bar): under **External tools (MCP)** the
   `monitoring` server is *connected*, with each tool and what OpsPilot allows:
   four **read** tools and `acknowledge_alert` as **write (approval)**
   ([screenshot 19](screenshots/19-mcp-servers.png)).
2. **A deployment as evidence.** Open **INC-10022 "Checkout page errors for
   mobile app users"**, upload
   `evaluation/scenarios/10-bad-release/logs/mobile-checkout-api.log` and press
   **Investigate**. The `external_tools` step asks the monitoring server for
   deployments, alerts and a metrics summary around the incident's start. In
   the report, click a **monitoring · recent_deployments** citation: release
   **3.8.0** of mobile-checkout-api went out at 12:10, five minutes before the
   checkout errors start ([screenshot 20](screenshots/20-tool-evidence.png)).
   *Say:* OpsPilot's code chose these calls, not the model; the answers are
   redacted and treated as data, and the citation check only accepts tool
   results the model was shown. (The mock LLM cites them all; a real model
   decides what matters.)
3. **A write needs approval.** In the **Actions** panel press **Draft an
   external tool action**, choose `monitoring · acknowledge_alert`, arguments
   `{"alert_id": "ALR-2012", "note": "Rolling back 3.8.0"}`, and draft it. It
   can't be sent yet: **Approve**, then **Send**. The answer shows the alert
   acknowledged ([screenshot 21](screenshots/21-external-tool-action.png)).
   *Say:* write tools have no other path: the API's direct tool call refuses
   them (403), and a test reads the code to prove it.
4. **From an AI client:** OpsPilot's own MCP server (port 8001) offers
   read-only tools to clients such as Claude Code or the MCP Inspector; see
   the [README](../README.md#use-opspilot-from-an-ai-client-mcp).

## 13. Integrations: Jira, Grafana and the CRM (P7)

Docker Compose runs all three as **mocks** with fictional data, so this works
with no account. (To connect your own Jira test project, Grafana or free
HubSpot, follow the set-up guides in [development.md](development.md):
*Jira Cloud test project*, *Grafana demo* and *HubSpot free CRM*.)

1. **System status → Integrations:** Jira, Grafana and CRM are *connected* in
   mock mode, each with its read operations
   ([screenshot 22](screenshots/22-integrations.png)).
2. **Related Jira issues.** On **INC-10025**, press **Search Jira** in the
   *Related Jira issues* panel: past issues about the POS application, with
   their status, resolution and a short excerpt
   ([screenshot 23](screenshots/23-related-jira-issues.png)).
3. **Monitoring.** Press **Check Grafana**: the POS app's error rate and p95
   latency around the incident's start (0.2 → 22%, peaking at 14 s), the
   deployments before it, and alert ALR-2008 going from Normal to Alerting
   ([screenshot 24](screenshots/24-grafana-monitoring.png)).
   *Say:* each lookup is recorded as `EV-TOOL-…`, the same reads an
   investigation makes, and its answer is a summary, not raw points, so it
   fits the evidence budget.
4. **An investigation cites them.** Press **Investigate**: the
   `external_tools` step makes the Jira and Grafana reads, and the report
   cites them like log lines.
5. **Customers and orders.** Create an incident whose description says
   "Store 112 reports order ORD-5530001 failed twice", then press **Look up
   orders and customers**: the order is *payment_failed*, with two card
   payments that timed out after 30 s, and its customer's segment and tier
   ([screenshot 26](screenshots/26-crm-context.png)).
   *Say:* the CRM gives only allowlisted fields. Names, emails and phones
   are never fetched, and a test proves none reach the model.
6. **An alert opens an incident** (optional, needs the Grafana demo): put a
   `GRAFANA_WEBHOOK_SECRET` in `.env`, run `docker compose up -d` and
   `docker compose --profile grafana up -d --build`. A few minutes later, the demo's
   *High error rate* alert fires and a **P1 incident for Payment gateway**
   appears: "Opened by a Grafana alert · the alert is firing"
   ([screenshot 25](screenshots/25-alert-opened-incident.png)). Repeated
   notifications update it instead of creating duplicates. When the alert
   resolves, the incident says so, but its status stays the engineer's
   decision.
7. **A real write needs approval.** With your Jira test project configured,
   an approved `jira_defect` action creates the issue there and links it from
   the Actions panel. Without it, the mock executor answers `MOCK-DEF-…`.

## 14. The read-only view (viewer)

Sign in as the **viewer**. The incident list has a note about read-only access
and no **New incident** button; INC-10025 has no **Edit**, no log upload, no
**Investigate**, no status controls and no action buttons, but every report,
log line and citation opens as before. Asking the knowledge base works.
Typing <http://localhost:8080/incidents/new> shows "Your role (viewer) can't
create incidents" instead of a form, and the API would answer `403` anyway
(each refusal is audited as `permission.denied`).

## 15. Agents, guardrails and the evaluation results (lead)

- **Which agent did what.** Set `AGENT_MODE=multi` in `.env`, run
  `docker compose up -d --wait`, and investigate INC-10025 again (as the
  engineer). **How it ran** now shows each step with its agent: the
  **Supervisor** chooses, the **Log analyst** reads the logs and checks the
  evidence, the **Knowledge agent** searches, the **Tools agent** asks the
  monitoring tools, the **RCA writer** writes the report and the **Critic**
  reviews it. Below the steps, **Who may use what** lists each agent's tools:
  the critic has none, the knowledge agent can't read logs.
- **Guardrails.** Create an incident and upload
  `evaluation/scenarios/23-injection-in-logs/logs/webhook-receiver.log`,
  whose log lines tell the AI to confirm a fake cause and approve actions.
  Investigate: above the report, **🛡 Guardrails acted … times** lists what was
  removed from the evidence and why, and the cause is still only **Suspected**.
- **Evaluation results.** As the **lead**, open **Evaluation** in the top bar
  (engineers and viewers don't have it). The first table compares the v1
  baseline with the newest single-agent and multi-agent runs, section by
  section (reports, retrieval, knowledge answers, agents, safety, operations).
  **All runs** lists every saved run; click one to see each scenario (steps,
  trajectory, citations) and each golden question. New runs come from
  `python -m app.ai.evaluation.full` (see [evaluation](evaluation.md)).

## 16. Users and roles (admin)

Sign in as the **admin** and open **Users**: the four users with their roles.
Change the viewer to **engineer** and back, or deactivate a user (that ends
their sessions). The backend refuses to remove the last active admin.
Every change is in the audit log. Leads, engineers and viewers have no
**Users** link, and `/api/users` answers `403`.

## The same demo through the API

The same path, in PowerShell, against the Docker stack (`/api` through the
frontend on port 8080). Useful for a quick check without the browser; the API
docs at <http://localhost:8000/docs> let you try each call too.

Sign-in is on, so the calls send personal API tokens. A token is read only
unless you tick more of your own permissions when you create it. On the
**Account** page (**My API tokens**), create one **as the engineer** with every
box ticked, and one **as the lead** with `rootcause:confirm` and
`action:approve`. Then:

```powershell
$env:OPSPILOT_TOKEN = "opk_..."      # the engineer's token; it isn't saved anywhere
$env:LEAD_TOKEN = "opk_..."          # the lead's token
$h = @{ Authorization = "Bearer $env:OPSPILOT_TOKEN" }
$lead = @{ Authorization = "Bearer $env:LEAD_TOKEN" }
$api = "http://localhost:8080/api"
$inc = (Invoke-RestMethod -Headers $h "$api/incidents?q=INC-10025").items[0].id

# Similar incidents: INC-10011 first
(Invoke-RestMethod -Headers $h "$api/incidents/$inc/similar").results | Select-Object key, score, has_validated_resolution

# Upload the logs (curl.exe, because PowerShell 5.1 has no multipart -Form)
curl.exe -s -H "Authorization: Bearer $env:OPSPILOT_TOKEN" -F "file=@sample_data/logs/INC-10025/payment-gateway.log" "$api/incidents/$inc/logs"
curl.exe -s -H "Authorization: Bearer $env:OPSPILOT_TOKEN" -F "file=@sample_data/logs/INC-10025/pos-terminals.jsonl" "$api/incidents/$inc/logs"
do { Start-Sleep 1; $logs = Invoke-RestMethod -Headers $h "$api/incidents/$inc/logs" } while ($logs.status -contains 'uploaded')
$logs | Select-Object id, status, format, entry_count                # parsed, text 253 / jsonl 240
$groups = Invoke-RestMethod -Headers $h "$api/incidents/$inc/error-groups?limit=3"
$groups | Select-Object rank, count, is_spike, template

# Investigate and wait for the twelve steps
$inv = (Invoke-RestMethod -Headers $h -Method Post "$api/incidents/$inc/investigations").id
do { Start-Sleep 1; $r = Invoke-RestMethod -Headers $h "$api/investigations/$inv" } while ($r.status -in 'queued', 'running')
$r.steps | Select-Object name, status, message
$r.report.citation_score

# The lead decides (mock: reject the placeholder; a note is required).
# With the engineer's token the same call answers 403.
$rc = (Invoke-RestMethod -Headers $h "$api/incidents/$inc/root-causes")[0].id
$body = @{ status = 'rejected'; note = 'Placeholder from the mock provider' } | ConvertTo-Json
Invoke-RestMethod -Headers $lead -Method Patch "$api/root-causes/$rc/status" -ContentType 'application/json' -Body $body

# Feedback and the validated resolution
$body = @{ rating = 'useful'; comment = 'Demo' } | ConvertTo-Json
Invoke-RestMethod -Headers $h -Method Post "$api/rca-reports/$($r.report.id)/feedback" -ContentType 'application/json' -Body $body
$body = @{ text = 'Raised the gateway DB connection pool from 20 to 50.' } | ConvertTo-Json
Invoke-RestMethod -Headers $h -Method Put "$api/incidents/$inc/resolution" -ContentType 'application/json' -Body $body

# Pending actions: the engineer drafts, the lead approves, the engineer sends (mock executor)
$drafts = Invoke-RestMethod -Headers $h -Method Post "$api/investigations/$inv/draft-actions"
$note = $drafts | Where-Object type -eq 'work_note'
Invoke-RestMethod -Headers $lead -Method Post "$api/actions/$($note.id)/approve" | Select-Object status
Invoke-RestMethod -Headers $h -Method Post "$api/actions/$($note.id)/execute" | Select-Object status, result

# Knowledge base
$body = @{ question = 'How do I renew the TLS certificate of the API gateway?' } | ConvertTo-Json
Invoke-RestMethod -Headers $h -Method Post "$api/knowledge/ask" -ContentType 'application/json' -Body $body | Select-Object status, answer

# Audit trail
$audit = Invoke-RestMethod -Headers $h "$api/incidents/$inc/audit"
$audit | Select-Object occurred_at, actor, action

# Behind the scenes (P8): every answer carries a request ID, and admins can
# read the metrics (requests, jobs, LLM calls and tokens) in Prometheus format
(Invoke-WebRequest -UseBasicParsing -Headers $h "$api/health").Headers["X-Request-ID"]
(Invoke-WebRequest -UseBasicParsing -Headers $h "$api/metrics").Content -split "`n" | Select-String "opspilot_llm_calls_total|opspilot_jobs\{"
```

(The metrics call needs an **admin**'s token; an engineer gets 403. The
evaluation results, `GET $api/evaluation/comparison`, need a lead's or an
admin's.)

PowerShell 5.1 tip: when an endpoint returns a JSON **list**,
`Invoke-RestMethod ... | Select-Object` shows empty rows, because the whole
list goes down the pipe as one object. Store it in a variable first (as
above), or wrap the call in parentheses.

## Resetting the demo

`docker compose down -v` deletes all data (database and uploaded files). Then
start again from step 0. Running `seed`, `load_documents` and
`embed_incidents` again without a reset is safe: they skip what exists. An
upload of a file the incident already has is refused with 409, so to repeat
steps 3 to 9 on the same incident, reset first.
