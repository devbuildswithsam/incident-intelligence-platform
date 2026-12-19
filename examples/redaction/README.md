# Custom redaction rules

Before any text leaves Incident Intelligence, redaction replaces personal data and
secrets with placeholders such as `<EMAIL_1>`. This applies to text sent to
an LLM, an embedding provider, LangSmith or an MCP client. The built-in rules
cover:
- emails, phone numbers and card numbers;
- tokens, keys and passwords;
- IPv4 addresses, with `REDACTION_REDACT_IPS=true`.

Redaction always runs and can't be turned off.

Your own systems have identifiers the built-in rules can't know: employee
IDs, contract numbers, internal host names. Add them as **custom rules**.

1. Copy the `REDACTION_CUSTOM_RULES=` line from [`custom-rules.env`](custom-rules.env) into `.env` and adapt the patterns. They are Python regular expressions; each rule's name becomes the placeholder (`<EMPLOYEE_ID_1>`).
2. Run `docker compose up -d`. An invalid pattern stops the backend at start-up with a message naming the rule.
3. See what the rules do to the sample lines (fictional):

   ```bash
   docker compose exec -T backend python - < examples/redaction/try_rules.py
   ```

   **You should see:**

   ```text
   Custom rules from REDACTION_CUSTOM_RULES: EMPLOYEE_ID, CONTRACT, INTERNAL_HOST

      2026-11-03 01:00:42 WARN  EMP-104233 changed db.pool.max_size on pay-db-01.corp.example.com
   -> 2026-11-03 01:00:42 WARN  <EMPLOYEE_ID_1> changed db.pool.max_size on <INTERNAL_HOST_1>
   ```

   Without Docker, from `backend/`, add your own text after `-`:
   `uv run python - "EMP-123456 restarted the job" < ../examples/redaction/try_rules.py`.

Notes:
- **Backslashes.** Write patterns without them where you can: `[0-9]` instead of `\d`, `[.]` instead of `\.`. Docker Compose and the backend read backslashes in `.env` differently. If you need one, use the double-quoted form shown in [`.env.example`](../../.env.example).
- **Placeholders are numbered per investigation.** The same value always gets the same placeholder within an investigation, so the model can still tell that two lines name the same host.
- **Already-indexed text keeps its old redaction.** Knowledge documents and incident profiles were redacted when they were embedded. After adding a rule, rebuild the index: `docker compose exec backend python -m app.scripts.reembed --start`.
