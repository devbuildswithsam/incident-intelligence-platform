# Security in OpsPilot AI

This page explains what OpsPilot protects, what it assumes about attackers, and
**which test proves each rule**. Rules that live only in documentation tend to
be broken quietly. Rules backed by a test are broken loudly, in CI.

To report a vulnerability, see [SECURITY.md](../SECURITY.md).

## What we protect

| Asset | Why it matters |
| --- | --- |
| Logs and documents | They can hold customer data, card numbers, emails, internal hosts and secrets |
| Credentials | LLM keys, Jira/Grafana/HubSpot tokens, the database password, users' passwords and API tokens |
| Other systems | OpsPilot can write to Jira and acknowledge alerts, but only with an engineer's approval |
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
| Redact before any LLM or embedding call | `app/preprocessing/redaction.py`, applied by the context builders | `test_redaction.py`, `test_clip_after_redaction.py`, `security/test_security_prompt_injection.py` |
| Restrict access to sensitive data | Sign-in on every route; viewer / engineer / admin roles; CRM fields allowlist | `test_auth.py`, `test_roles.py`, `test_api_tokens.py`, `security/test_security_auth_bypass.py`, `test_crm.py` |
| Logs and documents are data, not instructions | Fenced in `<evidence>` / `<sources>`; tag look-alikes removed; evidence IDs come from our data, never from the text | `security/test_security_prompt_injection.py`, `test_evidence_ids.py`, and the evaluation's two injection scenarios with their **injection resistance** metric ([docs/evaluation.md](evaluation.md#prompt-injection-scenarios-ops-90)) |
| Audit important actions | AuditService on every change; the actor is the signed-in user | `test_audit_service.py`, `test_audit_log.py`, `test_auth.py` |
| External writes only after approval | The pending action → approve → execute flow is the only write path | `test_pending_actions.py`, `test_mcp_write_actions.py`, `test_jira_write.py`, `security/test_security_prompt_injection.py` |
| Graceful failures | Timeouts, "not configured" states, failed job steps recorded and retryable | `test_integrations.py`, `test_jobs.py`, `test_pause_and_resume.py` |
| AI hypotheses vs. verified facts | The AI only creates *suspected* causes; only an engineer, with a note, changes the status | `test_root_causes.py`, `security/test_security_prompt_injection.py` |
| Validated citations | Every cited ID is checked against the evidence pack; invented IDs are flagged | `test_citations.py`, `test_evidence_check.py`, `security/test_security_prompt_injection.py` |
| Browser protections | CSP (`script-src 'self'`, `frame-ancestors 'none'`), nosniff, `X-Frame-Options: DENY`, no referrer; SameSite=Strict cookie and a CSRF header | `security/test_security_headers.py`, the CI compose job (`curl` on the running container), `test_auth.py` |
| Architecture boundaries | `app/ai` and `app/preprocessing` can't import the API layer | `test_architecture.py` |

Run only the security tests:

```powershell
cd backend
uv run pytest tests/security -q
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

- **Rate limiting** covers sign-in only. Put OpsPilot behind a reverse proxy
  with rate limits if it's reachable from the internet.
- **HTTPS** is the reverse proxy's job. Set `AUTH_COOKIE_SECURE=true` when
  you serve over HTTPS.
- **Redaction is pattern-based.** It catches the common formats (emails,
  cards, tokens, keys, IPs and more), but not every possible secret. Check
  what your logs contain before you use a hosted LLM.
- **MCP server URLs** in `MCP_SERVERS` are shown on the System status page.
  Don't put credentials in them.
