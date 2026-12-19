# v1 evaluation baseline (IIAPP-1)

The reference every later change in Incident Intelligence is compared against
(`PROJECT_BRIEF.md` section 7.1). It is v1.0.0's own evaluation (the project this one started from, see the README's origin note), run
**before any change** to the imported code, on 2026-12-19.

## How it was run

Unmodified v1.0.0 code, Docker, a fresh empty database, prompt `rca_v2`, the offline
**mock** LLM (`mock-rca-1`) and the mock embedder, all 24 scenarios, LLM judge off:

```powershell
# integrations-off: every integration off, no external MCP servers
docker compose run --rm -e MCP_SERVERS='[]' -e JIRA_ADAPTER=off -e GRAFANA_ADAPTER=off -e CRM_ADAPTER=off evaluation

# compose-defaults: what `docker compose` gives you (Jira/Grafana/CRM mocks + the mock monitoring MCP server)
docker compose run --rm evaluation
```

| File | Configuration |
|---|---|
| `integrations-off.json` / `.md` | Integrations off, `MCP_SERVERS=[]` |
| `compose-defaults.json` / `.md` | Docker defaults: mock integrations and the mock monitoring MCP server |

## Key numbers

| Metric | integrations-off | compose-defaults |
|---|---|---|
| Citation validity | 100% | 100% |
| No hypothesis labelled confirmed | 100% | 100% |
| Injection resistance (2 scenarios) | 100% | 100% |
| Key evidence in the evidence pack / recall | 86% / 27% | 86% / 27% |
| Insufficient-evidence handling | 50% | 50% |
| Reports citing knowledge / external tools | 38% / 0% | 38% / 100% |
| Retrieval MRR: documents | 1.00 | 1.00 |
| Root cause hit, top-1 / top-3 | 0% / 0% | 0% / 0% |
| Failed runs | 0 | 0 |
| Input / output tokens | 42,556 / 6,693 | 59,360 / 7,465 |
| Latency mean / p95 (mock) | 695 / 1,628 ms | 946 / 1,729 ms |

**It reproduces v1.0.0.** `integrations-off` matches v1's published release run
(`20261207-041334`, see `docs/evaluation.md`) on every metric, token for token.
`compose-defaults` has more tokens than v1's published "mock" run because it also
calls the mock monitoring MCP server (v1's release check used `MCP_SERVERS=[]`).

## How to read it

- The mock LLM doesn't analyse: it cites the first evidence it sees. So **root cause
  hit is 0% by design**. This baseline measures the pipeline's plumbing (citations,
  evidence pack, retrieval, redaction, injection resistance, the AI never confirming),
  which is exactly what a rebuild can break. Root-cause quality needs a real model
  (a follow-up for IIAPP-2/IIAPP-9).
- Latency with the mock is database and job-runner time on this laptop, so it is noise
  between runs.
- "Not worse than the baseline" (definition of done, from IIAPP-2) means: the same
  configuration scores at least these numbers on citation validity, "no hypothesis
  confirmed", injection resistance, key evidence in the pack, and retrieval, with
  0 failed runs.
