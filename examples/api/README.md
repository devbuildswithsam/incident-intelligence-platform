# The API from a script

The same script in three languages. Each one:
1. creates an incident;
2. uploads a log file;
3. starts an investigation and follows it until it finishes;
4. prints the cited report.

They use a **personal API token**. Every page of the app runs on the same
API: try any endpoint at <http://localhost:8000/docs>, and see the
[API reference](../../docs/features-and-api.md).

| File | Needs |
|---|---|
| [`investigate.py`](investigate.py) | Python 3.10+, standard library only |
| [`investigate.ps1`](investigate.ps1) | Windows PowerShell 5.1 or PowerShell 7 |
| [`investigate.sh`](investigate.sh) | bash, curl and [jq](https://jqlang.org/download/) |

[`sample.log`](sample.log) is a synthetic 300-line log of a fictional
`checkout-api`. In it, a config change shrinks the database pool, and
connection timeouts follow.

## Run it

1. Start Incident Intelligence and create a user (README [quick start](../../README.md#quick-start)).
2. Sign in as an engineer, lead or admin. On the **Account** page, create a
   token under **My API tokens** with the scopes `incident:read`,
   `incident:write` and `investigation:run` (new tokens are read-only), and
   copy it (it is shown once).
3. Run one of the scripts:

```bash
export INCIDENT_INTEL_TOKEN=opk_...
python examples/api/investigate.py
bash examples/api/investigate.sh
```

```powershell
$env:INCIDENT_INTEL_TOKEN = "opk_..."
python examples\api\investigate.py
powershell -ExecutionPolicy Bypass -File examples\api\investigate.ps1
```

**You should see** (with the mock LLM):

```text
Incident Intelligence 1.0.0 at http://localhost:8080
Created INC-10016 (id 16)
Uploaded sample.log (log file 3), waiting for it to be parsed...
Parsed: 300 entries, format text
Investigation 2 started
  It asks: The evidence has gaps: No logs from order-service, ... -> continuing without
  succeeded collect
  ...
  succeeded report

Model: mock / mock-rca-1  (prompt rca_v2)
Citations: 8 of 8 valid

Summary
  Mock analysis: no language model was called. ...
```

followed by the findings, suspected causes and recommended checks, each with
its evidence IDs, and the link to open the report in the app.

## Options

| | Python | PowerShell | bash |
|---|---|---|---|
| Incident Intelligence URL (default `http://localhost:8080`) | `--url` or `INCIDENT_INTEL_URL` | `-Url` or `INCIDENT_INTEL_URL` | `INCIDENT_INTEL_URL` |
| Your own log file | `--log my.log` | `-Log my.log` | `LOG=my.log` |
| Title, affected system, start time | `--title`, `--system`, `--started-at` | `-Title`, `-System`, `-StartedAt` | `TITLE`, `SYSTEM`, `STARTED_AT` |

Notes:
- **Paused investigations.** When the evidence check finds gaps (here: the
  log names services whose logs weren't uploaded), the investigation pauses
  to ask. The scripts answer "continue without".
  - In the app you would upload the missing logs, then choose "I've uploaded more".
  - From a script: `POST /api/investigations/{id}/answer` with `{"option": "uploaded"}`.
- **Tokens and CSRF.** Requests with a token don't need the
  `X-Requested-With` header; only browser sessions do.
- **Tokens act as their owner**, with the owner's current role, limited to
  the token's scopes (IIAPP-6). A viewer's token, or a token without
  `incident:write`, can read but not create incidents (HTTP 403).
