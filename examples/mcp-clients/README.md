# AI clients through MCP

OpsPilot runs a **read-only MCP server**. Through it, AI clients can search
incidents, read an incident with its report and review status, search the
knowledge base, and open the text behind an `EV-…` evidence ID. Results are
redacted, and every call is audited. See
[README, MCP](../../README.md#use-opspilot-from-an-ai-client-mcp).

There are two ways to connect.

## HTTP, with a personal API token (Docker Compose)

The `mcp` service listens on <http://localhost:8001/mcp> (only on
127.0.0.1). With sign-in on (the default), every request needs a personal API
token:
1. Create one on your **Account** page (**My API tokens**).
2. Keep the token in an environment variable, not in a file you might commit:

```bash
export OPSPILOT_TOKEN=opk_...          # PowerShell: $env:OPSPILOT_TOKEN = "opk_..."
```

- **Claude Code**, one command:
  `claude mcp add --transport http opspilot http://localhost:8001/mcp --header "Authorization: Bearer $OPSPILOT_TOKEN"`.
- **Or a project file:** copy [`mcp-http-token.json`](mcp-http-token.json) to `.mcp.json` in your project. Claude Code expands `${OPSPILOT_TOKEN}` from the environment, so the file holds no secret.
- **MCP Inspector:** run `npx @modelcontextprotocol/inspector`. Choose the transport *Streamable HTTP*, the URL `http://localhost:8001/mcp`, and the header `Authorization: Bearer opk_...`.

Check it from the command line (it lists the tools, then calls one):

```bash
docker compose exec -e OPSPILOT_TOKEN=$OPSPILOT_TOKEN backend python -m app.scripts.mcp_check --url http://mcp:8001/mcp --call search_incidents '{"limit": 3}'
```

## stdio, started by the client (without Docker)

The client starts the server as a child process, so no network port and no
token are involved. Whoever can start the process can already read the
database settings. The process needs:
- the repository with `backend/` set up (`uv sync`, see [docs/development.md](../../docs/development.md));
- a database it can reach.

For **Claude Desktop**:
1. Merge [`claude-desktop-stdio.json`](claude-desktop-stdio.json) into its configuration file (*Settings → Developer → Edit Config*).
2. Replace `/path/to/opspilot-ai` with your clone. On Windows, write it as `C:/Users/you/opspilot-ai`.
3. Restart Claude Desktop.

For **Claude Code**:

```bash
claude mcp add opspilot -- uv --directory /path/to/opspilot-ai/backend run python -m app.mcp.server
```

The audit log records stdio calls under `MCP_SERVER_ACTOR` (default
`mcp-client`), and HTTP calls under the token owner's email.

## Try asking

- "Which open P1 incidents are there, and what do their reports suspect?"
- "Show me INC-10025's error groups and the evidence behind its suspected cause."
- "What does our knowledge base say about database connection pool exhaustion?"
