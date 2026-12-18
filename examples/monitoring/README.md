# Monitoring: metrics, logs and LLM tracing

OpsPilot's observability is described in
[features and API, Observability](../../docs/features-and-api.md#observability-ops-91-adr-0018)
and [ADR 0018](../../docs/decisions/0018-observability.md). These examples
connect it to the usual tools.

## Prometheus

`GET /api/metrics` serves Prometheus text:
- requests by route and status, and their latency;
- jobs and the queue length;
- model calls, tokens and cost;
- MCP tool calls.

With sign-in on, only an admin or a scraper with `METRICS_TOKEN` may read it.

1. Choose a long random value and put it in OpsPilot's `.env` as
   `METRICS_TOKEN=...`. Then run `docker compose up -d`.
2. Save the same value in a file named `metrics_token` in this folder. It is
   ignored by Git; never commit it.
3. Start Prometheus with [`prometheus.yml`](prometheus.yml):

   ```bash
   cd examples/monitoring
   docker run --rm -p 127.0.0.1:9090:9090 \
     -v "$PWD/prometheus.yml:/etc/prometheus/prometheus.yml:ro" \
     -v "$PWD/metrics_token:/etc/prometheus/metrics_token:ro" \
     prom/prometheus
   ```

   In PowerShell, replace `$PWD` with `${PWD}` and the `\` line endings with backticks.
4. Open <http://localhost:9090/targets>. **You should see** the `opspilot`
   target **UP**. Try the query `sum by (route) (rate(opspilot_http_requests_total[5m]))`.

Without a token, a quick look as an admin: sign in, then open
<http://localhost:8080/api/metrics>.

## Logs

Set `LOG_FORMAT=json` in `.env` to get one JSON object per line. Log
collectors such as Loki, Fluent Bit or Vector can read that directly from
`docker compose logs`. Every line has the request's `request_id`; the same
ID is in the `X-Request-ID` response header and in error answers, so one
failing request can be followed through the API and the worker.

## Langfuse (LLM tracing)

Copy [`langfuse.env`](langfuse.env) into `.env` and fill in your project's
keys. Each investigation then appears in Langfuse as one trace, with a
generation per LLM call: model, tokens, latency, cost.
- Only **redacted** prompts and answers are sent, but it is still a copy of
  them in another system. Use a self-hosted Langfuse if that matters.
- A slow or failing Langfuse never stops an investigation.
- OpsPilot sends traces with Python's standard library, so there is nothing
  to install.
