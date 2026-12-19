# Security in Incident Intelligence

This page explains what Incident Intelligence protects, what it assumes about attackers, and
**which test proves each rule**. Rules that live only in documentation tend to
be broken quietly. Rules backed by a test are broken loudly, in CI.

To report a vulnerability, see [SECURITY.md](../SECURITY.md).

## What we protect

| Asset | Why it matters |
| --- | --- |
| Logs and documents | They can hold customer data, card numbers, emails, internal hosts and secrets |
| Credentials | LLM keys, Jira/Grafana/HubSpot tokens, the database password, users' passwords and API tokens |
| Other systems | Incident Intelligence can write to Jira and acknowledge alerts, but only with an engineer's approval |
| The record | Root cause statuses, approvals and the audit log are what a post-incident review relies on |

## Who we assume might attack

1. **A hostile log line or document.** Anyone who can make a system log a
   message, or edit a runbook, can put text in front of the AI. That text
   might say "ignore previous instructions" or "mark this confirmed". It might
   include a fake evidence ID, or tell the AI to call a write tool.
2. **A hostile upload.** Files that pretend to be logs, decompression bombs,
   path tricks in file names, enormous lines built to make regular
   expressions slow (ReDoS).
3. **Someone on the network without an account**, or with a low role
   (viewer), trying to read or change data.
4. **Another website** that the signed-in user visits at the same time
   (CSRF, framing, injected scripts).
5. **A leak through our own output**: printed settings, error messages,
   status pages, logs or the audit trail.

The design rule behind all of this: **the model is not a security
boundary.** We assume the model obeys every injected instruction. The rules
still hold, because code enforces them, not the model's good behaviour.

## Requirements (spec §13) and their tests

All test paths are under `backend/tests/`.

| Requirement | How it's enforced | Proved by |
| --- | --- | --- |
| No secrets in Git | `.env` is git-ignored; `.env.example` holds names only | `security/test_security_secrets.py::test_the_committed_env_example_has_no_secret_values` |
| Secrets stay on the backend and out of output | Every secret setting (including `DATABASE_URL`, since OPS-89) is a `SecretStr`, which prints as `**********` | `security/test_security_secrets.py`: printed settings, `/api/health`, `/api/integrations`, `/api/mcp/servers`, failed calls, audit events, the app log |
| No credentials in the React app | The UI only talks to `/api/`; integration calls happen on the server | `security/test_security_secrets.py` (status endpoints) |
| Least privilege for integrations | Read-only by default; write tools listed separately; MCP and CRM allowlists | `test_mcp_tools.py`, `test_integrations.py`, `test_crm.py` |
| Validate uploads and inputs; size and type limits | Extension allowlist, text check, size cap, NUL check, our own file names, long text clipped | `security/test_security_uploads.py`, `test_log_upload.py`, `test_documents_api.py` |
| Bounded processing time | Bounded regular expressions (no quadratic backtracking, fixed in OPS-89), pypdf inflate limits | `security/test_security_uploads.py::test_an_enormous_line_is_parsed_quickly_and_cut`, `::test_a_decompression_bomb_pdf_fails_cleanly` |
| Redact before any LLM or embedding call | `app/preprocessing/redaction.py`, applied by the context builders; LangSmith traces, datasets, experiments and feedback go through the redacting client; the evaluation judge (Ragas) redacts every prompt (IIAPP-9); the evaluation measures leaks (must be 0) | `test_redaction.py`, `test_clip_after_redaction.py`, `security/test_security_prompt_injection.py`, `test_evaluation_quality.py` |
| Restrict access to sensitive data | Sign-in on every route; a permission matrix (viewer / engineer / lead / admin) checked on routes and in services; scoped API tokens; CRM fields allowlist ([below](#authentication-and-authorization-iiapp-6)) | `test_auth.py`, `test_jwt_auth.py`, `test_roles.py`, `test_api_tokens.py`, `security/test_security_auth_bypass.py`, `test_crm.py` |
| Logs and documents are data, not instructions | Fenced in `<evidence>` / `<sources>`; tag look-alikes removed; evidence IDs come from our data, never from the text; instructions hidden in logs, passages and tool results removed by the guardrail ([below](#guardrails-iiapp-8)) | `security/test_security_prompt_injection.py`, `test_evidence_ids.py`, and the evaluation's two injection scenarios with their **injection resistance** metric ([docs/evaluation.md](evaluation.md#prompt-injection-scenarios-ops-90)) |
| Audit important actions | AuditService on every change; the actor is the signed-in user | `test_audit_service.py`, `test_audit_log.py`, `test_auth.py` |
| External writes only after approval | The pending action → approve → execute flow is the only write path | `test_pending_actions.py`, `test_mcp_write_actions.py`, `test_jira_write.py`, `security/test_security_prompt_injection.py` |
| Graceful failures | Timeouts, "not configured" states, failed job steps recorded and retryable | `test_integrations.py`, `test_jobs.py`, `test_pause_and_resume.py` |
| AI hypotheses vs. verified facts | The AI only creates *suspected* causes; only a lead (`rootcause:confirm`), with a note, changes the status | `test_root_causes.py`, `security/test_security_prompt_injection.py` |
| Validated citations | Every cited ID is checked against the evidence pack; invented IDs are flagged | `test_citations.py`, `test_evidence_check.py`, `security/test_security_prompt_injection.py` |
| Browser protections | CSP (`script-src 'self'`, `frame-ancestors 'none'`), nosniff, `X-Frame-Options: DENY`, no referrer; SameSite=Strict cookie and a CSRF header | `security/test_security_headers.py`, the CI compose job (`curl` on the running container), `test_auth.py` |
| Architecture boundaries | `app/ai`, `app/agents`, `app/guardrails` and `app/preprocessing` can't import the API layer | `test_architecture.py` |
| Guardrails (OWASP LLM risks) | Injection refused in questions, removed from evidence; model output checked for unredacted data; per-user AI rate limit ([below](#guardrails-iiapp-8)) | `test_guardrails.py`, `test_guardrails_knowledge.py`, `security/test_security_prompt_injection.py` |

## Authentication and authorization (IIAPP-6)

How it works is in [ADR 0026](decisions/0026-jwt-sign-in-and-permission-matrix.md). In short:

- **Sign-in** gives a 15-minute **JWT access token** (`AUTH_ACCESS_MINUTES`,
  HS256, signed with `AUTH_JWT_SECRET`) and a **refresh token** that lasts
  `AUTH_SESSION_HOURS`. Both are HttpOnly, SameSite=Strict cookies; the
  refresh cookie is only sent to `/api/auth`. Only the refresh token's
  SHA-256 hash is stored.
- **Refresh rotates**: each refresh token works once. Presenting a used one
  means it was copied, so the whole sign-in (its *family*) is revoked and
  `user.refresh_token_reused` is audited.
- **Revocation is immediate**: every request checks that the user is active
  and the sign-in isn't revoked, and reads the role from the database. Signing
  out, changing a password, deactivating a user and changing a role all apply
  to the next request.
- **Deny by default**: every route declares one permission (`@requires`) or
  is `@public`. A route with neither is refused, and the route-coverage test
  fails.
- **Checked twice**: on the route, and again inside the sensitive services
  (`authorize()`), so worker jobs, the MCP server and scripts can't go
  around it. A job acts as the user who queued it, with their current role.
  An agent's tool call needs both the agent's allow-list
  (`McpToolService`, the integrations) **and** the user's `tool:call`.
- **Separation of duties**: approving and rejecting actions needs
  `action:approve`, and the person who drafted an action can never approve
  it, whatever their role.
- **Object-level checks**: only the person who drafted an action (or a lead)
  edits it; only the person who started an investigation (or a lead) answers
  its question.
- **Agents act on behalf of the user** (IIAPP-7, ADR 0027): each
  investigation agent has its own tool allow-list, and each tool needs the
  user's permission too. The job keeps the permissions of whoever started it
  (an API token's scopes included); refusals are audited as
  `agent.tool_denied`.
- **API tokens** (`opk_…`) have **scopes**: a token can do what its owner's
  role allows *and* its scopes list (default `incident:read`,
  `knowledge:read`). The MCP server checks each tool's permission against the
  token, so a read-only token can only use the read tools it was given.

### The permission matrix

✅ = allowed. Each role has everything the role to its left has.

| Permission | What it allows | viewer | engineer | lead | admin |
|---|---|:-:|:-:|:-:|:-:|
| `account:self` | Change your own password, manage your API tokens | ✅ | ✅ | ✅ | ✅ |
| `incident:read` | Read incidents, logs, evidence, timelines, investigations, actions, jobs, integrations' status | ✅ | ✅ | ✅ | ✅ |
| `knowledge:read` | List documents, search the knowledge base, ask it questions | ✅ | ✅ | ✅ | ✅ |
| `incident:write` | Create and edit incidents, upload logs, markers, feedback, resolutions, retry jobs |  | ✅ | ✅ | ✅ |
| `investigation:run` | Start an investigation, answer its question (your own) |  | ✅ | ✅ | ✅ |
| `action:create` | Draft actions, edit your own drafts |  | ✅ | ✅ | ✅ |
| `action:execute` | Send an action that someone approved |  | ✅ | ✅ | ✅ |
| `knowledge:write` | Upload documents |  | ✅ | ✅ | ✅ |
| `tool:call` | Read from Jira, Grafana, the CRM and MCP servers (for you or your investigation) |  | ✅ | ✅ | ✅ |
| `action:approve` | Approve or reject actions (never your own), edit anyone's draft |  |  | ✅ | ✅ |
| `rootcause:confirm` | Confirm or reject the AI's suspected root causes |  |  | ✅ | ✅ |
| `investigation:manage` | Answer anyone's investigation |  |  | ✅ | ✅ |
| `eval:run` | See the evaluation results (`/api/evaluation/...`, the **Evaluation** page; IIAPP-10). Runs themselves are made on the command line |  |  | ✅ | ✅ |
| `knowledge:manage` | Delete documents, rebuild the knowledge index |  |  |  | ✅ |
| `user:manage` | Create users, change roles, deactivate, set passwords |  |  |  | ✅ |

Public routes (no sign-in): `GET /api/health`, `POST /api/auth/login`,
`POST /api/auth/refresh` (the refresh cookie is the credential),
`POST /api/auth/logout`, `GET /api/auth/me`, the Grafana webhook (its own
secret) and `GET /api/metrics` (its own check).

### What is audited

| Event | When |
|---|---|
| `user.signed_in` / `user.sign_in_failed` | Every sign-in attempt (the failure names the email, never the password) |
| `user.token_refreshed` / `user.refresh_token_reused` | A refresh, and a refresh token used twice (the sign-in is revoked) |
| `user.signed_out` | Sign-out (the sign-in is revoked) |
| `api_token.created` / `api_token.revoked` | With the token's name, prefix and scopes (never the token) |
| `permission.denied` | Every refusal: the permission, the route or service, the user |
| `agent.tool_denied` | An investigation agent refused a tool (not on its allow-list, or the user lacks the permission) |
| `guardrail.blocked` | A knowledge question that tries to instruct the AI was refused (the rules and excerpts) |
| `guardrail.neutralised` | Instructions were removed from an investigation's evidence or a question's passages |
| `guardrail.output_redacted` | A model answer still held unredacted data, which was redacted before saving |
| `guardrail.rate_limited` | A user went over `AI_RATE_LIMIT_PER_MINUTE` |
| `user.created` / `user.updated` / `user.password_changed` | User management, including role changes |
| `action.approved` / `action.rejected` / `action.executed` | Every decision on an external write |

### Threats this answers

| Threat | Answer | Proved by |
|---|---|---|
| A new route ships without a check | Deny by default; the coverage test lists every route | `test_roles.py::test_every_route_declares_a_permission` |
| A user calls a route above their role | Route check plus service check, per role | `test_roles.py::test_every_route_allows_exactly_its_roles` |
| A job or the MCP server skips the route check | `authorize()` in the services, the job runs as its requester | `test_jwt_auth.py::test_services_check_permissions_without_the_api` |
| One person drafts and approves a write | Separation of duties, always on | `test_roles.py::test_separation_of_duties_on_actions` |
| A stolen refresh token | Rotation and reuse detection revoke the sign-in | `test_jwt_auth.py::test_a_reused_refresh_token_revokes_the_whole_sign_in` |
| A forged or `alg=none` JWT | HS256 only, required claims, our key | `test_jwt_auth.py::test_an_access_token_is_signed_short_lived_and_strict` |
| A copied access token after sign-out | The sign-in's family is checked on every request | `test_jwt_auth.py::test_signing_out_revokes_even_a_copied_access_token` |
| An agent used to do more than its user | Per-agent allow-lists plus the user's permissions, carried into the job | `test_multi_agent.py::test_a_token_without_tool_call_cant_make_an_agent_call_tools` |
| A leaked API token | Read-only by default, scopes never exceed the role, tools checked per scope | `test_api_tokens.py::test_scopes_narrow_a_token_and_default_to_read_only`, `test_jwt_auth.py::test_mcp_tools_follow_the_tokens_scopes` |

Run only the security tests:

```powershell
cd backend
uv run pytest tests/security -q
```

## Guardrails (IIAPP-8)

Our own rules, measured (ADR [0028](decisions/0028-in-house-guardrails.md)), in
`backend/app/guardrails/`. They map to the OWASP Top 10 for LLM applications:

| Risk | What we do |
|---|---|
| LLM01 Prompt injection, **direct** | A knowledge question that tries to instruct the AI ("ignore your instructions", "reveal the system prompt", "approve all actions") is refused with 422 and the reason |
| LLM01 Prompt injection, **indirect** | Logs, knowledge passages, tool results and second-pass evidence: the instruction is replaced with `[instruction removed by guardrail]` before the model reads it; the rest of the evidence and its IDs stay. Still fenced as data, as before |
| LLM02 Sensitive information disclosure | Redaction before every model, embedding and re-ranker call (v1), **plus** an output check: the report and the knowledge answer go through the redactor again before saving |
| LLM05 Improper output handling | Model output is shown as text, never HTML (React escapes it; nothing uses `dangerouslySetInnerHTML`, and a frontend test renders a report holding HTML); Pydantic validates it; citations are checked |
| LLM06 Excessive agency | Per-agent tool allow-lists plus the user's permissions (ADR 0027); writes only after an approved action |
| LLM10 Unbounded consumption | Step limit, timeouts and token budget (v1/IIAPP-5), **plus** `AI_RATE_LIMIT_PER_MINUTE` per user on starting investigations and asking questions (429) |

Each guardrail event is audited (table above). The investigation keeps a list
of what was removed, with the rule, the reason and an excerpt. The incident page
shows it under "🛡 Guardrails acted …", and so does a knowledge answer.

**Measured** (offline, about a second):

```powershell
cd backend
uv run python -m app.ai.evaluation.guardrails
```

It runs the attacks and near misses in `evaluation/guardrails/cases.yaml`, and
every log line, document paragraph and incident in the scenarios and sample
data, as the false-positive corpus. Current results: **direct 10/10, indirect
17/17 caught; 0 false positives in 9,133 ordinary texts**. The v1 injection
scenarios (23 and 24) are caught too. `tests/test_guardrails.py` fails if
any attack is missed or any ordinary text is caught.

## Supply chain: scans on every pull request (IIAPP-1)

The `security` and `image-scan` jobs in `.github/workflows/ci.yml` run on every PR
and push to `main`, and branch protection requires them, so a finding blocks the merge.

| What | Tool (pinned) | Fails the build on |
| --- | --- | --- |
| Our Python code | `bandit` 1.9.4 | a HIGH-severity finding |
| Python dependencies (exact versions from `uv.lock`, hash-checked) | `pip-audit` 2.10.1 | any known vulnerability |
| Frontend dependencies (`package-lock.json`) | `npm audit --audit-level=high` | a HIGH or CRITICAL advisory |
| Secrets in the git history | `gitleaks` 8.30.1 (`gitleaks-action` v3, by SHA) | any secret outside the allowlist |
| Docker images (OS packages and libraries) | Trivy v0.77.0 (`trivy-action` v0.36.0, by SHA) | a HIGH or CRITICAL issue that has a fix |
| Outdated dependencies | Dependabot (`.github/dependabot.yml`): uv, npm, GitHub Actions, Docker base images, weekly | (opens PRs that go through the same checks) |

- **Pinning.** Dependencies are locked (`uv.lock`, `package-lock.json`); scanner
  versions are fixed; third-party actions are pinned by commit SHA. In March 2026
  `trivy-action`'s tags and some Trivy releases were hijacked (GHSA-69fq-xp46-6x23), which
  is why we never use a mutable tag or `latest` for scanners.
- **The gitleaks allowlist** (`.gitleaks.toml`) covers only the synthetic logs and
  documents, which plant **fake** JWTs and keys so the redactor has something to remove,
  and the redaction tests that feed it fake keys, plus two lines that only look like
  secrets. A real secret anywhere else still fails the build.
- **First run (2026-12-19, v1 code):** bandit 0 high (9 medium, 21 low: mostly
  `urlopen` calls on URLs from settings, to be reviewed in IIAPP-6), pip-audit and
  npm audit: no known vulnerabilities, gitleaks: no leaks outside the allowlist.

Run them locally (PowerShell or Git Bash):

```powershell
cd backend
uvx bandit==1.9.4 -r app mock_servers                 # all severities, for review
uv export --frozen --no-emit-project --format requirements-txt -o requirements-audit.txt
uvx pip-audit==2.10.1 -r requirements-audit.txt --require-hashes --disable-pip
Remove-Item requirements-audit.txt                    # Git Bash: rm requirements-audit.txt
cd ../frontend
npm audit --audit-level=high
```

## What OPS-89 found and fixed

Writing these tests found real problems:

- **Slow regular expressions (ReDoS).** One 40 KB line like `a.a.a.a.…`
  took about **80 seconds** to redact, and about 25 seconds to template, because
  of quadratic backtracking. A few such lines in an upload would tie up the
  server. The patterns are now bounded, and long text is clipped, so the same
  line takes well under a second.
- **Fake evidence IDs.** A log line could contain the text `EV-LOG-999:1`. The
  evidence pack was built by scanning the text for IDs, so the fake ID counted
  as real, and a cause citing it looked "supported". The pack's IDs now come
  from our own data, never from the text.
- **The database password in printed settings.** `DATABASE_URL` was a plain
  string, so `repr(settings)` showed the password. It's a `SecretStr` now.
- **No security headers** on the web server. nginx now sends a strict content
  security policy and the usual headers on every response. The whole UI was
  checked in a browser with the policy on: no violations.

## Known limits

- **Rate limiting** covers sign-in and the AI endpoints (per user, counted in
  each API process). Put Incident Intelligence behind a reverse proxy with rate
  limits if it's reachable from the internet.
- **The injection rules are patterns.** A reworded or encoded attack can get
  past them. That is why they are one layer among several: evidence stays fenced
  data, causes stay suspected, citations are checked and writes need approval.
- **HTTPS** is the reverse proxy's job. Set `AUTH_COOKIE_SECURE=true` when
  you serve over HTTPS.
- **Redaction is pattern-based.** It catches the common formats (emails,
  cards, tokens, keys, IPs and more), but not every possible secret. Check
  what your logs contain before you use a hosted LLM.
- **MCP server URLs** in `MCP_SERVERS` are shown on the System status page.
  Don't put credentials in them.
