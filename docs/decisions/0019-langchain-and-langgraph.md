# 0019. LangChain for models and prompts, LangGraph for the investigation workflow

- **Status:** Accepted (decided in `PROJECT_BRIEF.md` section 6; recorded under IIAPP-1).
- **Date:** 2026-12-19
- **Jira:** IIAPP-1 (adopted in IIAPP-2, IIAPP-5, IIAPP-7). Supersedes the provider part of
  [0008](0008-investigation-pipeline-and-rca-schema.md) (done in IIAPP-2) and the
  orchestration part of [0014](0014-agent-workflow-orchestration.md) once IIAPP-5 lands.

## Context

v1 has its own LLM provider interface (one OpenAI-compatible adapter plus a mock) and
its own step runner for the investigation (`app/jobs/registry.py`, `Pause` for
"ask the engineer"). Both work, and ADR 0014 deliberately chose them over LangGraph
for a single linear pipeline.

Incident Intelligence needs more than a linear pipeline: a single-agent graph first,
then a **multi-agent** investigation (supervisor + log analyst, knowledge agent,
tools agent, RCA writer, critic), human-in-the-loop that survives restarts, per-agent
tool allow-lists and hard limits on steps. Doing that on our own runner means
re-inventing routing, checkpointing and interrupts. The project is also meant to use
the tools found in real enterprise AI apps.

## Decision

- **LangChain** (`langchain` 1.x, `langchain-core`) for chat models, prompt templates,
  tools and **Pydantic structured output**. Providers through their integration
  packages: `langchain-groq`, `langchain-google-genai`, `langchain-ollama`.
  Retries with `.with_retry(...)`, fallback model with `.with_fallbacks([...])`.
- **As built in IIAPP-2** (`backend/app/ai/llm/`): `build_llm(settings)` returns a
  `ChatLlm` for `LLM_PROVIDER` (mock, groq, gemini, ollama). Its `generate_structured`
  calls `with_structured_output(schema, method=..., include_raw=True)` and returns the
  raw answer text, so the existing validate-then-repair-once flow and the citation
  check stay as they were. SDK exceptions become our own error kinds
  (`app/ai/errors.py`); the SDKs' own retries are off so ours can count attempts for
  `llm_calls`. The offline mock is our own `MockChatModel` (a `BaseChatModel`), not
  `GenericFakeChatModel`: the fake has no structured output, and the mock must keep
  v1's answers so the evaluation stays comparable with the baseline. Prompts are
  `ChatPromptTemplate`s whose text is unchanged from v1 (the system prompt is a fixed
  `SystemMessage`, because its JSON examples contain braces).
- **Provider-side schema checks** (IIAPP-12): Groq validates tool-call answers on its
  server and answers HTTP 400 `tool_use_failed` when the model's answer breaks the
  schema. That is a bad *answer*, not a refused request: `ChatLlm` hands the model's
  text (`failed_generation`) back like any answer, so the repair step runs. Without
  that text it is a bad response; other 400s stay "rejected".
- **LangGraph** (`langgraph` 1.x) for the investigation as a `StateGraph`:
  `interrupt()` / `Command(resume=...)` for "ask the engineer", the **Postgres
  checkpointer** (`langgraph-checkpoint-postgres`) for state that survives restarts,
  in the same Postgres as the rest of the data. A setting (`AGENT_MODE`) chooses the
  `single` or `multi` graph.
- The **multi-agent supervisor is our own graph** (a supervisor node routing to
  specialist nodes), not the `langgraph-supervisor` package, which is archived.
- `app/ai/` keeps its rule: no FastAPI imports. The worker still runs investigations
  as jobs; the graph runs inside the job.

Things to remember (checked 2026-12-19):

- LangGraph's default `recursion_limit` is now very high (10007). **Always pass an
  explicit `recursion_limit`** (from settings) so a looping graph stops early.
- `with_structured_output` defaults differ by provider (function calling vs JSON
  schema): always pass `method=` explicitly.
- LangChain 1.0 moved legacy chains, `langchain.retrievers` (e.g. MultiQueryRetriever)
  and output-fixing parsers to `langchain-classic`. We don't depend on it: query
  rewriting is our own small step.
- On resume after an `interrupt`, the node runs again from its start: keep
  side effects before `interrupt()` idempotent and don't wrap `interrupt()` in a bare
  `try/except`.
- Async psycopg doesn't work with Windows' default ProactorEventLoop. In Docker
  (Linux) this doesn't matter; local Windows runs use the sync `PostgresSaver` or a
  selector event loop.

## Alternatives considered

- **Keep v1's own provider interface and step runner.** The simplest option, and
  it works for one linear pipeline. It doesn't give us interrupts with checkpoints,
  graph routing, or multi-agent patterns without writing them ourselves, and the
  brief asks for the enterprise tools.
- **Plain provider SDKs (`openai`, `groq`) + our own graph code.** Fewer dependencies,
  but structured output, retries, fallbacks and tracing would all be ours to build.
- **Other agent frameworks (CrewAI, AutoGen, PydanticAI).** Fine tools, but the brief
  settles on LangChain + LangGraph, and LangGraph's checkpointer and `interrupt` fit
  our pause-and-ask flow directly.

## Consequences

- More dependencies (LangChain core, provider packages, LangGraph, checkpointer,
  psycopg pool). They're pinned in `uv.lock` and scanned in CI (`pip-audit`).
- Redaction still happens in our code **before** any text reaches a LangChain model;
  LangChain is not a security boundary.
- Evaluation must show the rebuilt pipeline is not worse than the v1 baseline
  (`evaluation/baseline-v1/`).
