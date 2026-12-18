# Screenshots and demo video

Screenshots of Milestone 1 (v0.1.0), taken from a fresh Docker Compose run
with the **sample data only** (all fictional), following the
[demo script](../demo-script.md).

**Status:** taken on 5 Dec 2026 from v0.1.0 (mock LLM and mock embedder).
Number 6 was retaken and 16 to 18 added for v0.2.0 (P5, the adaptive
investigation), on the same day, with fictional incidents made for the shots
and the evaluation scenarios' logs (05 and 16). Numbers 19 to 21 were added
for v0.3.0 (P6, MCP), with the mock monitoring server and the bad-release
scenario's log (10). Numbers 27 to 29 were added for v0.5.0 (P8, sign-in) on
7 Dec 2026, with three fictional users made for the shots.
They were captured with a headless Microsoft Edge driven by a small Playwright
script outside the repo, at 1440 × 900. The v1.0.0 demo video is recorded
by [`record-demo.mjs`](record-demo.mjs), in this folder.

## Demo video

**[Watch the v1.0.0 demo (about 2 min, WebM, 15 MB)](https://github.com/devbuildswithsam/opspilot-ai/releases/download/v1.0.0/opspilot-ai-v1.0.0-demo.webm)**:
an asset of the [v1.0.0 release](https://github.com/devbuildswithsam/opspilot-ai/releases/tag/v1.0.0).

It has on-screen captions and no sound, and it shows:
1. signing in;
2. INC-10025 and its similar past incidents;
3. two log files turned into error groups, and the timeline;
4. an investigation running live, and the report with checked citations: an SOP passage and the external tools' results;
5. rejecting the AI's suspected cause with a note;
6. approving and sending a work note;
7. the knowledge base answering, then saying "not enough evidence".

The report comes from the **mock provider** (no model is called), and the
captions say so. Recorded on 7 Dec 2026 from a fresh Docker Compose copy,
with the sample data only and a fictional admin (`admin@example.com`).
Every caption's frame was checked for personal data before release.

The first video, for v0.1.0 (1 min 40 s, no sign-in), is still attached to
the [v0.1.0 release](https://github.com/devbuildswithsam/opspilot-ai/releases/download/v0.1.0/opspilot-ai-v0.1.0-demo.webm).

### Recording it again

[`record-demo.mjs`](record-demo.mjs) drives a headless Microsoft Edge with
[Playwright](https://playwright.dev/) and records the video. Run it against
a **fresh** OpsPilot: the script uploads INC-10025's logs and changes its
data.

1. Start a separate copy with its own data and ports, so yours is untouched:
   - clone the repository into a new folder (its Docker volumes get that folder's name);
   - in its `.env`, set other ports (`OPSPILOT_WEB_PORT=18080`, …);
   - run `docker compose up --build -d --wait`.
2. Create an admin (`users create admin@example.com --role admin`), then run `seed`, `load_documents` and `embed_incidents` (README quick start).
3. In an empty folder: `npm init -y`, `npm install playwright-core`, and copy `record-demo.mjs` there. Then run:

   ```powershell
   $env:DEMO_EMAIL = "admin@example.com"; $env:DEMO_PASSWORD = "<its password>"
   $env:OPSPILOT_REPO = "C:\path\to\the\clone"   # for the sample log files
   node record-demo.mjs http://localhost:18080 video
   ```

4. The video is `video/<random>.webm` (1440 × 900).
   `video/frames/NN.png` holds one screenshot per caption: look through
   them for anything that isn't fictional before you publish.
5. Remove the copy:
   - `docker compose down` in its folder;
   - delete its two volumes by name (`docker volume rm <folder>_pgdata <folder>_uploads`);
   - delete the folder.

## Screenshots

| # | Screenshot | What it shows |
|---|---|---|
| 1 | [![Incident list](01-incident-list.png)](01-incident-list.png) | The 15 sample incidents with status and priority badges, search and filters |
| 2 | [![Incident overview](02-incident-overview.png)](02-incident-overview.png) | INC-10025: incident fields, status control, history, and **Similar incidents** with INC-10011 first and its *Validated resolution* badge |
| 3 | [![Logs and error groups](03-logs-error-groups.png)](03-logs-error-groups.png) | Two parsed log files (`text`, `jsonl`) and **Error groups** with the spike on top |
| 4 | [![Log line evidence](04-log-line-evidence.png)](04-log-line-evidence.png) | A sample line of the top error group highlighted in the entry viewer |
| 5 | [![Timeline](05-timeline.png)](05-timeline.png) | Incident times, first errors, spikes, changes found in the logs, and an engineer-added marker (`EV-MRK-…`) |
| 6 | [![Investigation steps](06-investigation-steps.png)](06-investigation-steps.png) | The eleven investigation steps (v0.2.0) with enough evidence: the question and the second pass are skipped, each with its reason |
| 7 | [![RCA report](07-rca-report.png)](07-rca-report.png) | The report: summary, findings with citation links (`EV-LOG`, `EV-GRP`, `EV-DOC`, `EV-INC`), 12 of 12 citations valid |
| 8 | [![Cited passage](08-cited-passage.png)](08-cited-passage.png) | The SOP passage the model was shown, opened from its citation (redacted) |
| 9 | [![Root cause review](09-root-cause-review.png)](09-root-cause-review.png) | The AI's cause as *Suspected*, and the engineer's status form with *Rejected* and a note |
| 10 | [![Pending actions](10-pending-actions.png)](10-pending-actions.png) | A draft Jira defect (Edit / Approve / Reject) and an executed work note with its `MOCK-WN-…` reference |
| 11 | [![History](11-history.png)](11-history.png) | The audit history: uploads, investigation, status change, feedback, actions, resolution |
| 12 | [![Knowledge answer](12-knowledge-answer.png)](12-knowledge-answer.png) | A cited answer from the knowledge base with one passage open |
| 13 | [![Insufficient evidence](13-knowledge-insufficient.png)](13-knowledge-insufficient.png) | An off-topic question gets "insufficient evidence" instead of a guess |
| 14 | [![Documents and index](14-knowledge-documents.png)](14-knowledge-documents.png) | The documents *ready* with chunk counts, and the search index status |
| 15 | [![System status](15-status.png)](15-status.png) | API and database *ok* |
| 16 | [![Waiting for you](16-waiting-for-you.png)](16-waiting-for-you.png) | v0.2.0: only edge-proxy logs, which blame `order-api`. The investigation stops and asks: upload more, or continue without it (with the deadline) |
| 17 | [![Evidence check gaps](17-evidence-check-gaps.png)](17-evidence-check-gaps.png) | v0.2.0: after "Continue without it", the report's **Evidence check** lists the gap, apart from the AI's own missing evidence |
| 18 | [![Insufficient evidence](18-insufficient-evidence.png)](18-insufficient-evidence.png) | v0.2.0: an incident with no logs. Every model step is skipped with its reason, no model is called, and the report says what to upload |
| 19 | [![MCP servers](19-mcp-servers.png)](19-mcp-servers.png) | v0.3.0: **System status** lists the external MCP servers. The mock monitoring server is connected; each tool shows what OpsPilot allows (read, or write only with approval) and the server's own description |
| 20 | [![A cited tool result](20-tool-evidence.png)](20-tool-evidence.png) | v0.3.0: INC-10022's report cites `EV-TOOL-17`; the panel shows what OpsPilot asked the monitoring server and its (redacted) answer: release 3.8.0 deployed at 12:10 |
| 21 | [![External tool action](21-external-tool-action.png)](21-external-tool-action.png) | v0.3.0: an engineer's `acknowledge_alert` action, approved and sent through the MCP executor, with the tool's answer |
| 22 | [![Integrations](22-integrations.png)](22-integrations.png) | v0.4.0: **System status → Integrations**: Jira, Grafana and the CRM, each *connected* in mock mode, with its read operations |
| 23 | [![Related Jira issues](23-related-jira-issues.png)](23-related-jira-issues.png) | v0.4.0: INC-10025's related past Jira issues (mock), each recorded as `EV-TOOL-…` |
| 24 | [![Grafana monitoring](24-grafana-monitoring.png)](24-grafana-monitoring.png) | v0.4.0: **Check Grafana** on INC-10025: the POS app's metrics summarised around the start, and alert ALR-2008 going to Alerting |
| 25 | [![An alert opened this incident](25-alert-opened-incident.png)](25-alert-opened-incident.png) | v0.4.0: a P1 incident opened by the local Grafana demo's *High error rate* alert through the webhook, with the alert text as received |
| 26 | [![CRM context](26-crm-context.png)](26-crm-context.png) | v0.4.0: **Customers and orders (CRM)**: orders named in the incident and its logs, their failed card payments and their customers, with no personal data |
| 27 | [![Sign-in](27-sign-in.png)](27-sign-in.png) | v0.5.0: the **sign-in page**. Every page sends you here until you sign in; it says how to create the first user |
| 28 | [![Users](28-users.png)](28-users.png) | v0.5.0: the admin's **Users** page: three fictional users, one per role (admin, engineer, viewer), with their status and last sign-in |
| 29 | [![API tokens](29-api-tokens.png)](29-api-tokens.png) | v0.5.0: an engineer's **Account** page with **My API tokens**: two tokens, shown only by their first characters, each with its expiry and a Revoke button |

## Taking them again

1. Fresh data: `docker compose down -v`, then `docker compose up --build -d --wait`.
   (Or use a separate project, `docker compose -p opspilot-shots …`, to keep
   your own data.)
2. `seed`, `load_documents` and `embed_incidents` (README quick start).
3. Browser window 1440 × 900, light theme, zoom 100%. No personal data on
   screen.
4. Walk through the [demo script](../demo-script.md) and save the PNGs with the
   file names above. Keep each under about 500 KB.
