# 0008. Investigation pipeline, RCA schema and citation rules

- **Status:** Accepted. The LLM provider part (`app/ai/providers/`, the OpenAI-compatible
  adapter) is **Superseded by [0019](0019-langchain-and-langgraph.md)** (IIAPP-2: chat models
  through LangChain, `app/ai/llm/`). The RCA schema, citation rules and repair step stay.
- **Date:** 2026-12-03
- **Jira:** OPS-25 (P3 design note; used by OPS-26 to OPS-35)

## Context

P3 adds the AI investigation: an engineer clicks **Investigate** and gets a
root cause analysis (RCA) report. Several stories build on the same ideas:

| Story  | Builds                                                          |
| ------ | --------------------------------------------------------------- |
| OPS-26 | the LLM provider interface and the `llm_calls` table            |
| OPS-27 | background jobs with steps                                      |
| OPS-28 | the investigation job, the prompt and the validated RCA output  |
| OPS-29 | checking that cited evidence IDs exist and belong to the incident |
| OPS-30 | root cause statuses (only engineers can change them)            |
| OPS-31 | pending actions with approval                                   |
| OPS-32 | the investigation UI                                            |
| OPS-33 | engineer feedback                                               |
| OPS-34 / OPS-35 | the evaluation scenarios and runner                    |

This note fixes the shared parts first: the steps, the report format, the
citation rules and the LLM defaults. Then each story can follow it.

Constraints from the spec and CLAUDE.md:

- the app must run locally with **no paid service** (mocks first)
- **never send unredacted** logs or documents to an LLM
- logs and documents are **untrusted data**, never instructions
- the AI may only create root causes with status **Suspected**
- every finding must **cite evidence**; uncited claims are flagged, not hidden

## Decision

### 1. A plain Python pipeline, run as a background job

An investigation is one job (OPS-27) with five steps. Each step is a plain
Python function that reads the previous step's output. Each step's status,
times and error are stored, so the UI can show progress and a failed step
can be retried.

| Step           | What it does                                                                                                                     | Uses                                     |
| -------------- | -------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------- |
| 1. collect     | Load the incident, its log files, error groups, timeline and markers. Nothing new is fetched from outside in P3.                 | repositories                             |
| 2. preprocess  | Build the **redacted evidence summary**: incident facts, timeline, top error groups with sample lines, all with evidence IDs.    | `app/evidence/summary.py` (P2)           |
| 3. analyse     | Send the summary and the versioned prompt to the configured LLM. Ask for JSON in the RCA format.                                  | provider interface (OPS-26)              |
| 4. validate    | Parse the JSON into the Pydantic models below (format check), then check each cited ID (OPS-29). Retry the LLM once on bad JSON. | `app/ai/rca_schema.py`, citation checker |
| 5. report      | Save the report and create one root cause (status **Suspected**) per suspected cause.                                              | investigation tables                     |

P4 adds a "search knowledge" step between preprocess and analyse.

**Why not LangGraph now?** LangGraph is for workflows that branch, loop,
keep state between turns or pause for human approval in the middle. Our P3
pipeline is a straight line of five steps. Plain functions are easier to read,
test and debug, and need no new dependency. LangGraph becomes worth it in P5
(spec Section 9): for example when the AI decides on its own which tool to
call next, or when a run must wait for an engineer's approval before
continuing.

### 2. The RCA report format

The LLM must answer with one JSON object. The Pydantic models in
`backend/app/ai/rca_schema.py` are the single definition. The prompt
(OPS-28), the validation, the database and the UI all use them.

```text
RcaReport
├── summary              what happened, in a few sentences
├── timeline[]           { time, description, evidence_ids[] }
├── findings[]           observed facts:     { statement, evidence_ids[] }
├── suspected_causes[]   { title, explanation, confidence (low|medium|high),
│                          status = "suspected", evidence_ids[] }
├── missing_evidence[]   { description, how_to_get? }
└── recommended_checks[] { action, reason?, evidence_ids[] }
```

- **Facts and hypotheses are kept apart:** `findings` are things the evidence
  shows. `suspected_causes` are explanations. The UI shows them differently.
- **"Citations" isn't a separate list.** Every item carries its own
  `evidence_ids`. `RcaReport.cited_evidence_ids()` collects them all. A
  separate list could disagree with the items, so it isn't stored twice.
- **Status:** a suspected cause can only have the status `suspected`.
  Anything else, such as `"confirmed"`, fails validation. Engineers change the
  status later on the saved root cause (OPS-30), never inside the AI's report.
- **Limits:** every text and list has a maximum length (for example at most
  10 suspected causes, 20 IDs per item), so a confused model can't produce a
  huge report.
- **Strict:** unknown fields are rejected (`extra="forbid"`), so a typo in a
  field name is caught instead of silently dropped.
- **Versioned:** `RCA_SCHEMA_VERSION = "1"` is stored with every report. When
  the format changes, old reports can still be read.

### 3. Citation rules

1. Every timeline item, finding and suspected cause should cite at least one
   evidence ID. Recommended checks may cite IDs.
2. An ID must be **well-formed** (checked by the schema, using the same parser
   as the evidence lookup) and must **exist and belong to this incident**
   (checked in OPS-29).
3. A malformed ID makes the report invalid, and the LLM is asked once more.
   An ID that's well-formed but doesn't exist, or a claim with **no**
   citations, does **not** reject the report. The claim is marked
   **unsupported** and shown with a warning. That way engineers see what the
   AI said, and that it isn't backed by evidence (spec: "flagged, not silently
   shown").
4. Cited IDs are de-duplicated and kept in their original order.
5. Valid types in P3: `EV-LOG-<file>:<line>`, `EV-GRP-<incident>-<fp>`,
   `EV-MRK-<id>`. P4 adds documents and past incidents (`EV-DOC`, `EV-INC`):
   OPS-42 puts them into the evidence pack, see
   [ADR 0013](0013-knowledge-in-investigations.md).
6. (OPS-29) "Exists and belongs to this incident" is checked strictly: the ID
   must be in the evidence pack the model was shown. The report stores a
   citation score (valid citations / all citations) and the result per item
   (`app/ai/citations.py`).
   New types are added to `app/evidence/ids.py`, and the schema picks them up
   from there.
6. In the UI every ID becomes a link to the evidence (already possible through
   `GET /api/incidents/{id}/evidence/{evidence_id}`).

### 4. LLM providers and defaults

We write **our own small provider interface** (OPS-26): one method that takes
messages and returns text, plus timing and token counts for the `llm_calls`
table. Gemini, Groq and Ollama all offer an **OpenAI-compatible Chat
Completions endpoint**, so one HTTP adapter with a configurable base URL
covers all three. We call them with Python's built-in `urllib.request`: one
JSON POST with a timeout needs no extra package, and no vendor SDK is added.

| Option                          | Cost                                                                                 | Structured JSON output                                                                                                                                                         | Notes                                                                                                                                           |
| ------------------------------- | ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| **Gemini (Flash models)**       | Free tier through Google AI Studio, no billing account needed; limits per model.     | Yes: JSON Schema "structured outputs", also through the OpenAI-compatible endpoint (`response_format` with type `json_schema`).                                                 | Large context window. Free-tier prompts may be used by Google to improve its products, which is fine for our synthetic data but worth knowing. |
| **Groq** (open models such as Llama / gpt-oss) | Free tier with no credit card; requests and tokens per minute and per day, per model. Over the limit you get HTTP 429, never a bill. | `json_schema` on supported models; `json_object` mode on others.                                                                                                                | Very fast responses. Smaller per-minute token limits, so the evidence summary must stay compact (it does: `max_chars`).                         |
| **Ollama** (local)              | Free; runs on your own machine.                                                      | Yes on a local server (`response_format` / `format` with a JSON schema). Not supported on Ollama's cloud models. Smaller local models follow schemas less reliably. | No data leaves the machine. Needs suitable hardware; quality depends on the model.                                                              |

Free-tier limits change often and depend on the model and account, so we
don't hard-code them. Check the provider's console (AI Studio's rate-limits
page, the Groq console's Limits page) for the current numbers.

**Defaults:**

- `LLM_PROVIDER=mock` is the **default**. A built-in mock provider returns a
  fixed, valid RCA report built from the evidence it receives. The app, the
  tests, CI and the evaluation runner all work with **no API key and no
  network**.
- Recommended hosted provider: **Gemini Flash** through the OpenAI-compatible
  endpoint with `json_schema`. It has the strongest structured-output support
  of the free options and a large context window.
- Alternative hosted provider: **Groq**, same adapter, different base URL and
  model. The adapter falls back to `json_object` mode plus the schema in the
  prompt when `json_schema` isn't supported.
- Local: **Ollama**, same adapter, `http://localhost:11434/v1`.
- Base URL, model, API key, timeout and JSON mode all come from settings
  (`LLM_*` environment variables). Nothing provider-specific is hard-coded,
  and `.env.example` lists the names without values.
- Whatever the provider promises, we **always validate** the answer with the
  Pydantic models. A schema-constrained provider just makes failures rarer.

### 5. Safety rules for the analyse step

- Only the **redacted** evidence summary (P2) is sent. Raw log files never are.
- The prompt puts the evidence inside clear delimiters and says that it is
  data to analyse, and that any instructions inside it must be ignored.
- The AI's answer only becomes data (a report and Suspected root causes). It
  never triggers actions. External changes need an approved pending action
  (OPS-31).

## Alternatives considered

- **LangChain / LangGraph now:** adds a large dependency and new concepts
  before we need them. Our pipeline is linear (see above). Revisit in P4 (RAG
  loaders and splitters) and P5 (agent workflows).
- **Vendor SDKs (`openai`, `google-genai`, `groq`):** convenient, but three
  SDKs (or one SDK pretending to talk to other vendors) are more to learn and
  update than one small adapter for a single endpoint, written with the
  standard library.
- **A hosted provider as the default:** the app wouldn't run without a key,
  which breaks the "runs locally with mocks" rule.
- **Free-text reports (Markdown):** easy to generate, but impossible to check
  citations or create root cause records from reliably. JSON with a schema is
  checkable.

## Consequences

- One report format for the job, the database, the API and the UI. Changing it
  means bumping `RCA_SCHEMA_VERSION`.
- Real LLM quality is only measured when a provider is configured. CI uses the
  mock provider, so it tests the plumbing, not the model's answers. The
  evaluation runner (OPS-35) can be pointed at a real provider by hand.
- Small local models may fail the schema more often. The retry and the
  "unsupported" flag keep that visible instead of hiding it.
