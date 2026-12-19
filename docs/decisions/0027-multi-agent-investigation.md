# 0027. Multi-agent investigation: a code supervisor, specialist agents and per-agent tools

- **Status:** Accepted (IIAPP-7, under the owner's batch approval of the brief, sections 6 and 8).
- **Date:** 2026-12-19
- **Builds on:** [0019](0019-langchain-and-langgraph.md) (LangGraph, our own supervisor graph),
  [0025](0025-investigation-graph-runner.md) (the graph runner),
  [0026](0026-jwt-sign-in-and-permission-matrix.md) (permissions).

## Problem

The brief asks for a multi-agent investigation next to the single agent: a
**supervisor** routing to a log analyst, a knowledge agent, a tools agent, an
RCA writer and a **critic** that replaces v1's second pass. `AGENT_MODE`
chooses the mode. Each agent must have its own tool allow-list, checked
together with the user's permissions, so an agent never does what its user
couldn't. Both modes must pass the same tests.

## Simpler alternative

Keep one graph and only rename its steps after agents. That is cheap, but it
has no supervisor and no allow-lists, so it wouldn't show the routing or the
least-privilege design the brief asks for.

The opposite option is an **LLM supervisor** that picks the next agent, as
in many examples. It would add a model call after every agent (cost and
time), behave differently from run to run, fail offline with the mock model,
and give a prompt injection in a log line a way to steer the workflow (for
example to skip the critic).

## Decision

1. **A second graph** (`app/jobs/types/investigation_multi.py`, job type
   `investigation_multi`) on the same graph runner. It has the same
   checkpoints, retries, the question to the engineer (`interrupt`), and the
   same limits (`INVESTIGATION_MAX_STEPS`, timeout, token budget).
   `investigations.agent_mode` records which mode ran (migration 0034).
2. **The supervisor is code** (`app/agents/supervisor.py`, `next_agent`).
   After every agent it reads the state and picks the next agent:
   - the log analyst, then the question to the engineer when there are gaps;
   - the knowledge agent, the tools agent, the RCA writer and the critic;
   - one revision if the critic sent the report back;
   - then the report.

   The same state always gives the same answer, it is tested without a
   database, and nothing in the evidence can change the route. The route is
   shown in "How it ran". An LLM supervisor can be added later behind the
   same function if the agents ever become open-ended.
3. **The agents reuse the single agent's steps.** For example, the RCA
   writer is preprocess + analyse + validate. Redaction, the fenced
   evidence, the citation check, the repair call and "suspected only" are
   therefore the same code in both modes, and a fix applies to both.
4. **The critic replaces the second pass.** It reads the citation check of
   the draft. If the draft is weak, the critic sends it back with its notes,
   **once**: there is no route back after a revision. The revision is kept
   only if it is better supported. The critic itself has no tools and makes
   no model call.
5. **Per-agent tool allow-lists** (`app/agents/toolbox.py`):

   | Agent | May use |
   |---|---|
   | log analyst | `logs.read`, `engineer.ask` |
   | knowledge agent | `knowledge.search`, `incidents.similar` |
   | tools agent | `mcp.read`, `integration.read` |
   | RCA writer | `logs.read`, `model.call` |
   | critic | nothing |
   | single agent (`investigator`) | everything |

   Each tool also needs the user's permission: `mcp.read` and
   `integration.read` need `tool:call`; `model.call` and `engineer.ask` need
   `investigation:run`; the reads need `incident:read` or `knowledge:read`.
   - A refused optional tool is skipped, and the report is written without it.
   - A refused model call fails the investigation with the reason.
   - Every refusal is audited as `agent.tool_denied`.
6. **The job keeps the user's permissions.** When an investigation is
   started, its job payload stores the starter's permissions. For an API
   token, those are the token's scopes. The worker acts with those
   permissions, intersected with the user's current role. So a token without
   `tool:call` can't get an agent to call Jira or an MCP server, even in the
   background, and a user who is demoted while the job waits loses those
   rights too.
7. The unused `AGENT_RECURSION_LIMIT` setting is removed:
   `INVESTIGATION_MAX_STEPS` already caps both graphs.

## Consequences

- `AGENT_MODE=multi` gives the same report and the same guarantees as single
  mode, with a visible route and agents ("How it ran" shows supervisor,
  log_analyst, …, critic). Every test in `tests/test_investigations.py`
  runs in both modes.
- Multi mode makes no extra model calls: the supervisor and the critic are
  code. Its cost is a few more graph steps (supervisor visits).
- The evaluation can compare the modes: `python -m app.ai.evaluation.run
  --agent-mode multi`. IIAPP-9 adds the trajectory metrics.
- Agents still can't choose tools or their arguments: the planned reads come
  from settings and the incident, as before (OPS-71). If that changes, the
  allow-list and permission check are already in place.
