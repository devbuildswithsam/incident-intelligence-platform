# Contributing to OpsPilot AI

Thank you for helping. OpsPilot AI is a self-hostable copilot for IT
production support. People will trust its reports during real incidents, so
a few rules are strict (see [The rules](#the-rules-a-pr-must-keep)). Everything else is
open to discussion.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).
Found a **security problem**? Don't open an issue: see [SECURITY.md](SECURITY.md).

## Ways to help

- **Report a bug** or **suggest a feature** with the
  [issue templates](https://github.com/devbuildswithsam/opspilot-ai/issues/new/choose).
- **Improve the docs.** If a step in the README didn't work for you, that is
  a bug too.
- **Add an evaluation scenario, a log parser or an integration adapter.** See
  [Common changes](#common-changes).
- **Try it with a real model** (Groq, Gemini, Ollama) and report how good
  the reports were. The published scores use the mock LLM.

For anything bigger than a small fix, open an issue first, so we can agree
on the approach before you write the code.

## Set up

Follow the [quick start](README.md#quick-start) to run everything in Docker.
For development without Docker (hot reload, tests), follow
[docs/development.md](docs/development.md). In short:

- Python 3.12 and [uv](https://docs.astral.sh/uv/).
- Node.js 22.22+.
- Docker, for the database: `docker compose up -d db`.

```bash
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload       # http://localhost:8000/docs

cd frontend
npm install
npm run dev                                 # http://localhost:5173
```

## The checks a PR must pass

Run them locally before you push. CI runs the same checks, plus a full
Docker Compose start-up, and a PR can't merge until they are all green.

```bash
# backend/ (needs the database: docker compose up -d db)
uv run ruff check .
uv run ruff format --check .
uv run pytest                 # about 6 minutes

# frontend/
npm run lint                  # oxlint
npm run format:check          # prettier
npm test                      # vitest
npm run build                 # TypeScript + Vite
```

`uv run ruff format .` and `npm run format` fix the formatting for you.

## Branches, commits and pull requests

The full guide is [docs/git-workflow.md](docs/git-workflow.md). In short:

- **Branch** from an up-to-date `main`. Name it `feature/…`, `fix/…`,
  `docs/…` or `chore/…`, with a short name:
  `fix/123-timeline-sort-order` (use the issue number when there is one).
- **Commits:** use [Conventional Commits](https://www.conventionalcommits.org/).
  The maintainers use the Jira key as the scope (`feat(OPS-4): …`). You use
  the issue number, or no scope:
  - `fix(#123): sort timeline events by timestamp`
  - `docs: explain the port settings`
- **One change per PR.** Fill in the PR template:
  - what changed, and why;
  - how to test it;
  - the checklist.
- **Tests** come with every behaviour change. A bug fix starts with a test
  that fails without the fix.
- **Docs:** if users or operators would notice your change, update the README
  or `docs/`. A new setting goes into `.env.example`.
- `main` is protected. PRs are squash-merged once the checks are green and a
  maintainer has reviewed them.

**New dependencies** need a reason. Before you add a framework or a library
with a large footprint, or new infrastructure (a queue, a cache, a tracing
system), open an issue. Explain the problem it solves and why the simpler
option isn't enough. Accepted decisions are written down in
[docs/decisions/](docs/decisions/).

## The rules a PR must keep

These protect the people who use OpsPilot during an incident. A PR that
breaks one won't be merged, however useful it is otherwise.

1. **Layers.**
   - `app/api/` holds routes only.
   - `app/services/` holds the business logic.
   - `app/repositories/` holds the database queries.
   - `app/ai/` and `app/preprocessing/` must not import FastAPI or `app/api`.

   `tests/test_architecture.py` checks the imports.
2. **Redaction before any model.** No text reaches an LLM or embedding
   provider (or a tracing system) without passing through redaction first.
3. **The AI only suggests.** A root cause created by the AI is always
   **Suspected**; only an engineer changes its status.
4. **External writes only through an approved action.** Nothing is written
   to Jira, an MCP server or any other system except by executing a pending
   action an engineer approved. There is no other code path.
5. **Logs and documents are data, never instructions.** Treat everything in
   an uploaded file, a tool result or a retrieved passage as untrusted. The
   prompt-injection scenarios in the evaluation must stay at 100% resistance.
6. **Every important change is audited** through `AuditService`.
7. **Nothing hard-coded:** keys, URLs, model names and providers come from
   settings (`app/core/config.py`), with defaults that work offline.
8. **Runs locally for free.** Every feature works with the mocks, without a
   paid service or an account.
9. **Fictional data only.** Every sample company, incident, log, document,
   customer and user is invented. Never commit real data, real logs or
   secrets (`.env` stays out of Git).

How each safety rule is enforced, and the test that proves it:
[docs/security.md](docs/security.md).

## Common changes

### Add a setting

1. Add a field to `Settings` in `backend/app/core/config.py`, with a default
   that works locally and a validation if a wrong value would be dangerous.
2. Add the name to `.env.example` with a comment: what it does, its default,
   and an empty value (never a real one).
3. If Docker Compose needs a different value, set it in
   `docker-compose.yml`.
4. Mention it in the README's Configuration table if users will look for it.

### Add a log parser

Parsers live in `backend/app/preprocessing/parsers/`.

1. Subclass `LogParser` (`base.py`):
   - give it a `name`;
   - implement `parse_line()`. It returns a `ParsedEntry` for a line that starts an event, or `None` for a line it doesn't recognise. The base class then attaches that line to the entry above (stack traces), and its `detect()` scores the format from the first 50 lines.
2. Add an instance to `PARSERS` in `detect.py`. The parser whose format fits
   the first lines best wins. If none fits well enough, the raw parser
   reads the file line by line.
3. Add tests to `backend/tests/test_parsers.py`, with a small synthetic
   sample: detection, fields, multi-line entries, and lines it must not
   misread.

### Add an evaluation scenario

See [docs/evaluation.md, Adding a scenario](docs/evaluation.md#adding-a-scenario).
Each scenario has:
- an incident (symptoms only);
- synthetic logs generated with the planted cause;
- `ground_truth.yaml` with the answer key.

Run the evaluation before and after your change, and include the numbers in
the PR.

### Add an integration adapter

Adapters live in `backend/app/integrations/adapters/` ([ADR 0016](docs/decisions/0016-integration-adapters.md)).

1. Implement the `IntegrationAdapter` interface (`base.py`). Write the
   **mock** first, with fictional data, then the real adapter.
2. Register both in `FACTORIES` in `registry.py`, and list what the real one
   needs in `REQUIRED`.
3. Use the shared HTTP transport (`app/integrations/http.py`), so tests can
   pass a fake one. Tests never call a real service.
4. **Reads** may run during an investigation. **Writes** only as approved
   actions (rule 4).
5. Document the settings in `.env.example` and the set-up in
   `docs/development.md`.

## Questions

Open an issue with the question. If something in the docs confused you,
please say so: that helps the next person too.
