# 0015. MCP: the official SDK, our own trust and permission rules

- **Status:** accepted (option A). Chosen by Claude under the owner's P6 go-ahead on 2026-12-05; the owner reviews it.
- **Date:** 2026-12-05
- **Story:** OPS-67 (epic OPS-48, P6). Builds on ADR 0008 (investigation
  pipeline), ADR 0009 (jobs) and ADR 0014 (our own job runner).

## Context

P6 has two goals (spec Module 7, epic OPS-48):

1. **Incident Intelligence as an MCP client:** an investigation can call tools on other
   systems. Example: a monitoring tool's "recent deployments".
2. **Incident Intelligence as an MCP server:** an AI client such as Claude can read
   Incident Intelligence's incidents, without being able to change anything.

**MCP in one paragraph.** The Model Context Protocol is JSON-RPC 2.0 with a
fixed set of methods. Examples: `tools/list` ("what can you do?"), and
`tools/call` with a tool name plus JSON arguments, which returns content
blocks. A **server** describes each tool with a name, a description, a JSON
Schema for its arguments, and *annotations* (hints like "read-only").
Messages travel over a **transport**:

- **stdio:** the client starts the server as a child process and talks
  through its stdin/stdout. This is how Claude Code and Claude Desktop run
  local servers.
- **Streamable HTTP:** POST requests to one URL such as `/mcp`. Use this
  when client and server run in different containers.

**What we have.**

- Sync FastAPI and SQLAlchemy; jobs run in a worker (ADR 0009).
- Every external write goes through `ApprovedAction` (`app/integrations/actions.py`).
  Only an approved pending action can produce one, and executors accept
  nothing else.
- A redactor that every text passes through before it reaches a model.
- Citable evidence IDs (`EV-LOG`, `EV-DOC`, …) and a citation check.

The new parts have to fit those rules, not the other way round.

## The prototype

To see the real API rather than guess, I installed the SDK in a scratch
project (outside the repo). The current release is **`mcp` 2.3.0**
(October 2026, MIT licence, Python ≥ 3.10). I then wrote a two-tool
server: a read-only `recent_deployments` and a write `acknowledge_alert`.

| Check | Result |
|---|---|
| Server: `MCPServer` with `@server.tool(annotations=ToolAnnotations(readOnlyHint=True))` | Works. The JSON Schema is built from the type hints; bad arguments come back as `is_error=True` with the validation message, so no crash |
| Plain (sync) Python functions as tools | Run in a worker thread (`anyio.to_thread`), so our sync services can be called directly |
| Client over **stdio** (`Client(StdioServerParameters(...))`) | Works: starts the server, lists the tools, calls them |
| Client over **streamable HTTP** (`Client("http://…/mcp")`, server from `streamable_http_app()` under uvicorn) | Works |
| Client **in-process** (`Client(server)`) | Works with no network or subprocess, which is ideal for tests |
| Version 2 changes | `FastMCP` is now `MCPServer`, and result fields are snake_case (`is_error`, `structured_content`). Most tutorials online show version 1 |

**Footprint.** It adds **12 packages**: `mcp`, `mcp-types`, `jsonschema`
(+ `referencing`, `rpds-py`, `attrs`, `jsonschema-specifications`), `pyjwt`,
`cryptography` (+ `cffi`, `pycparser`), `sse-starlette`, and `pywin32` on
Windows only. Starlette, uvicorn, pydantic, httpx2, anyio and
python-multipart are already in our lock file. The largest addition is
`cryptography` (for its OAuth support, which we don't use yet). That's
acceptable for a server-side app, and it's a well-maintained package.

## Decision

**Option A: use the official `mcp` SDK (pinned `>=2.3,<3`), and keep the
trust and permission rules in our own code.**

The SDK handles the protocol: versions, the handshake, the transports and
schema validation. Everything that decides *what is allowed* and *what an
LLM gets to see* stays ours, in the existing layers.

### Where things go

| Part | Place | Story |
|---|---|---|
| Incident Intelligence MCP server (read-only) | `backend/app/mcp/server.py`, run as `python -m app.mcp.server` over stdio (Claude Code / Desktop) or `--http` (a Docker Compose service, port 8001 on 127.0.0.1). It calls the existing **services**, never the database directly | OPS-68 |
| Mock monitoring server (fictional) | `backend/mock_servers/monitoring/`, with a Compose service. Synthetic deployments, metrics and alerts for the sample systems. *Changed in OPS-69:* it lives under `backend/` to reuse the dependencies and the image (simpler than a second project and lockfile), but it never imports `app`, and a test checks that | OPS-69 |
| MCP client and tool registry | `backend/app/integrations/mcp/`, behind the adapter rule. `app/ai` and `app/preprocessing` never import it | OPS-70 |
| Investigation step | the job runner (ADR 0014), as a skippable step | OPS-71 |
| Write tools | a new pending-action type, executed only from an `ApprovedAction` | OPS-72 |

**Sync code and the async SDK.** The SDK is async (anyio); our services
and worker are sync. The client wraps each use in `anyio.run(...)`: open,
call, close, with a timeout (`MCP_CALL_TIMEOUT_SECONDS`). This is simple
and stateless, and it's safe in the worker and in sync routes, which run in
a thread with no event loop. Persistent connections can come later if
calls become frequent.

### Trust rules

1. **A tool result is untrusted data, like a log line.** It is shortened
   (`MCP_RESULT_MAX_CHARS`), **redacted** with the same redactor as the
   evidence summary, and given to the model inside a fenced
   `<tool_result>` block that the prompt marks as data, not instructions.
   Any fence tags inside a result are removed.
2. **Every call is recorded** in a new `mcp_tool_calls` table: server, tool,
   arguments, status, duration, the redacted result, and the investigation
   or action it belongs to. It is also audited. A call's row ID is its
   evidence ID, **`EV-TOOL-<id>`**, which the citation check accepts only
   if the model was shown it (the same rule as `EV-DOC`).
3. **No unredacted text leaves Incident Intelligence.** The Incident Intelligence MCP server returns
   incident fields and report text as stored; log-derived text (error
   templates, samples) goes through the redactor first.
4. **Servers and tools descriptions are untrusted too.** They are shown to
   engineers on System status, never pasted into a prompt as instructions.

### Permission model

- **Servers are configured, not discovered:** a `MCP_SERVERS` setting (JSON)
  lists each server's name, URL (or stdio command) and its tools under
  `read_tools` and `write_tools`. **A tool that isn't listed can't be
  called**, even if the server offers it.
- **The stricter label wins.** A tool listed under `read_tools` whose
  server annotates it as *not* read-only is treated as a write tool, and
  System status shows the mismatch. We never trust a server's
  `readOnlyHint` to *grant* read access; we only use it to *take it away*.
  A server that says nothing about a tool (no annotation) leaves the setting
  in charge (OPS-70).
- **Read tools:** the investigation may call them, with arguments built by
  Incident Intelligence's code (for example the affected system and the incident's time
  window). In P6 the model doesn't choose tools or arguments. *OPS-71:* each
  server's `investigation_calls` in `MCP_SERVERS` lists them, with
  placeholders (`{affected_system}`, `{started_at}`, `{incident_ref}`) that
  the incident fills in. They must be read tools (checked at startup).
- **Write tools:** only through a pending action that an engineer approved
  (OPS-72). The client's write method takes an `ApprovedAction`, exactly
  like today's executors, and a test checks no other code calls it.
  *OPS-72:* a new action type `mcp_tool` (`{server, tool, arguments,
  reason}`); drafting and executing both check the tool is in the server's
  `write_tools`. `McpToolService.call_write(ApprovedAction)` is called only
  by `McpWriteExecutor`, which only `ActionService.execute` builds. The
  developer check script calls read-only tools only, so it is no side door.
- **The Incident Intelligence MCP server is read-only.** It has no write tools at all,
  and no authentication in P6 (as for the REST API; that comes in P8).
  Its HTTP port binds to `127.0.0.1` by default.

### Baseline

The numbers P6 is compared with are P5's final run, `20261205-124529`
(see `docs/evaluation.md`, "P6 baseline"). With no MCP server configured,
the evaluation must give exactly the same numbers.

## Alternatives considered

- **B: our own JSON-RPC client and server.** The core is small (about
  400 lines for stdio and HTTP), but the protocol is still moving. Protocol
  versions 2025-06-18 and 2026-07-28 changed sessions, discovery, caching
  and logging, and the SDK's "auto" mode already copes with both old and
  new servers. Keeping up with that is work that teaches little about AI
  engineering, and a half-compatible client would fail with real servers
  in P7. Rejected.
- **C: the SDK's version 1 (`mcp<2`).** Most online examples use it, but it
  speaks only the older handshake and is in maintenance. Starting a new
  integration on it means a migration later. Rejected.
- **D: LangChain's MCP adapters.** These turn MCP tools into LangChain tools
  for a LangChain agent. We have no LangChain agent (ADR 0014), and in P6
  Incident Intelligence's code chooses the tools, not the model. It would add a
  framework for nothing. Rejected.
- **Let the model pick tools (function calling).** That's more agent-like,
  but it opens a prompt-injection path from logs to tool calls, and our
  providers' tool-calling support differs (Groq, Gemini, Ollama, the mock).
  Possible later for *read* tools inside the same allowlist; not in P6.

## Consequences

- **Easier:**
  - Claude Code can read Incident Intelligence incidents with one command (`claude mcp add`).
  - Any MCP server becomes evidence by adding it to `MCP_SERVERS`.
  - Tests use the SDK's in-process client, with no ports or subprocesses.
- **Harder:**
  - Two new long-running containers (the Incident Intelligence MCP server and the mock
    monitoring server) in Docker Compose.
  - Async code at the edges. It's kept inside `app/integrations/mcp/` and
    `app/mcp/` only.
- **Remember:**
  - Version 2 attribute names are snake_case.
  - The SDK checks the HTTP `Host` header (DNS-rebinding protection), so
    the Compose service names must be allowed in its transport security
    settings.
  - Pin `<3` and read the migration guide before upgrading.
- **Unchanged:**
  - No LangGraph and no LangChain.
  - External writes still only from an approved action.
  - The AI still only creates *Suspected* root causes.
