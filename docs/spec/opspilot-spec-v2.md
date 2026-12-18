**OPSPILOT AI**

AI-Powered IT Production Support

& Incident Investigation Copilot

PROJECT VISION • REQUIREMENTS • FEATURES • ARCHITECTURE • ROADMAP

A shareable project brief and implementation guide for Claude Code

*Open-source • Self-hostable • Modular • Human-supervised*

**Version 2.0 • December 2026**

Supersedes version 1.0

# Document purpose

This document consolidates the project vision and requirements for OpsPilot AI. It is intended to be shared with Claude Code or another AI coding assistant as the source of truth for understanding the project.

It describes what we are building, why we are building it, target users, workflows, planned capabilities, technology choices, architecture, open-source strategy, security expectations, and phased development roadmap.

> **Important:** this is the long-term product vision. It is not an instruction to implement every feature immediately. Development must proceed incrementally, one task at a time, starting with a small working local application.

## What changed in version 2.0

Version 2.0 incorporates the review findings agreed before implementation started:

| **\#** | **Change**                                                                                                           | **Where it lives**            |
|--------|----------------------------------------------------------------------------------------------------------------------|-------------------------------|
| 1      | Human approval and audit logging foundations moved earlier. No external write can happen without an approved action. | Sections 5 (Module 8), 10, 14 |
| 2      | AI evaluation starts in P3 with 10–20 synthetic incidents that have known root causes.                               | Sections 5 (Module 8), 14, 19 |
| 3      | Log preprocessing, error grouping, timeline generation and PII redaction run before anything is sent to an LLM.      | Sections 5 (Module 2), 6, 13  |
| 4      | Investigations run as background jobs with step-by-step progress tracking.                                           | Sections 5 (Module 3), 10     |
| 5      | Human-controlled root cause statuses: Suspected, Under Investigation, Confirmed, Rejected.                           | Sections 5 (Module 3), 7      |
| 6      | Embedding model/version metadata stored; re-embedding planned for model changes.                                     | Section 5 (Module 4)          |
| 7      | Optional Ollama / local LLM support.                                                                                 | Sections 9, 14                |
| 8      | Evidence traceability: findings link to exact log lines, documents, metrics and historical incidents.                | Sections 5 (Module 3), 7      |
| 9      | Engineer feedback on RCA quality and validated resolutions.                                                          | Section 5 (Module 8)          |
| 10     | LLM observability: token usage, latency and estimated cost; Langfuse or similar as an option.                        | Sections 5 (Module 8), 9      |
| 11     | Technology adoption rule: each framework or piece of infrastructure is introduced only when a feature needs it.      | Section 9                     |
| 12     | First completion target is a working P0–P4 application.                                                              | Section 14                    |

# 1. Project overview – what are we building?

## Project name

OpsPilot AI – AI-Powered IT Production Support & Incident Investigation Copilot.

## Project definition

OpsPilot AI is a generic, open-source, self-hostable AI application that helps IT support and operations engineers investigate production incidents, analyse logs, identify potential root causes, retrieve relevant knowledge, and prepare evidence-backed investigation and resolution reports.

The application brings incident details, logs, monitoring information, historical defects, CRM/business data, and technical knowledge together in one interface. An engineer should be able to select an incident, click Investigate, follow the investigation’s progress, and receive a structured report in which every finding links back to the evidence it is based on.

OpsPilot AI is an assistant, not an autonomous replacement for engineers. The engineer remains responsible for validating findings, deciding root cause status, and approving important actions.

# 2. Why are we building it?

## Current problem

Production support investigations often require engineers to move between multiple systems: an ITSM platform, log viewers, monitoring dashboards, defect trackers, CRM applications, documents, and historical incident records. Engineers manually collect and correlate information, identify patterns, investigate possible causes, and prepare reports. This can be repetitive and time-consuming.

## Primary objectives

- Reduce manual investigation effort and repeated switching between tools.

- Speed up incident analysis by identifying relevant errors, patterns, and possible failure points.

- Improve RCA quality with structured reports supported by traceable evidence.

- Reuse historical knowledge by finding similar incidents, defects, resolutions, SOPs, and technical documents.

- Centralise investigation information in one interface.

- Suggest logical troubleshooting steps based on available evidence.

- Reduce repetitive work by drafting incident updates, work notes, Jira defects, and investigation summaries.

- Make support knowledge searchable and reusable across incidents, including resolutions validated by engineers.

## Additional objectives

- Build a practical AI Full Stack engineering portfolio project with measurable results (evaluation scores, latency, cost).

- Learn and implement LLM integration, RAG, embeddings, AI agents, MCP, LangChain, and LangGraph – each where it has a clear job.

- Create a modular architecture that developers can extend with their own integrations.

- Publish the project as a reusable open-source GitHub repository.

# 3. Target users

- L1, L2, and L3 Production Support Engineers

- Application Support Engineers

- Site Reliability Engineers (SREs)

- DevOps and IT Operations Engineers

- Incident Managers

- Technical Support Teams

## Example user journey

Rahul is an L3 support engineer at a fictional company, ABC Technologies. A production POS application starts failing transactions. Rahul opens OpsPilot AI, selects the incident, and clicks Investigate. The investigation runs in the background while Rahul watches each step complete: logs parsed, errors grouped, timeline built, similar incidents found, report drafted. The report lists suspected root causes, each linked to the exact log lines and documents behind it. Rahul checks the evidence, moves one cause to Under Investigation, rejects another, and later marks the first one Confirmed with a note. He records the validated resolution, which becomes searchable knowledge for future incidents.

All example companies, incidents, logs, and customer data in the public project must be fictional or synthetic.

# 4. How the application receives information

## A. Manual data input

Users must be able to provide information manually when automatic integrations are unavailable or unsuitable.

- Enter an incident ID or incident details.

- Upload application, server, POS, infrastructure, or other logs.

- Upload PDF, TXT, and Markdown documents.

- Upload SOPs, RCA reports, technical documentation, and troubleshooting guides.

- Provide relevant customer, transaction, or system information.

- Paste error messages, stack traces, or other diagnostic text.

## B. Automatic data collection

Users can configure external integrations once. After configuration, OpsPilot AI can retrieve relevant information when an investigation is started or triggered.

| **External system**        | **Potential information retrieved**                                            |
|----------------------------|--------------------------------------------------------------------------------|
| ServiceNow or another ITSM | Incident details, priority, description, status, work notes, timestamps        |
| Dynatrace                  | Application errors, traces, events, service health, performance information    |
| Grafana                    | Dashboard metrics and monitoring information                                   |
| Jira                       | Historical bugs, defects, tasks, comments, and resolutions                     |
| CRM                        | Customer, vehicle/product, transaction, order, or related business information |
| Other systems              | Information exposed through configurable REST APIs or MCP tools                |

Possible triggers:

- An engineer clicks Investigate.

- A new incident notification arrives through a webhook.

- A scheduled polling job detects a new or updated incident.

> **Integration constraint:** cloning the repository will not automatically connect it to an organisation’s ServiceNow, Jira, Grafana, Dynatrace, or CRM. Each organisation must configure its own API endpoints, credentials, permissions, and scopes. API availability and data formats vary by deployment. If an integration is not configured or cannot retrieve data, manual upload and mock-data modes must remain available.

The preferred experience is hybrid: use configured integrations automatically where possible, and allow manual uploads as a fallback. Retrieval should be limited to relevant services, systems, identifiers, and incident time windows.

## C. Data preparation before AI (new in v2.0)

Whatever the source, collected data passes through a deterministic preparation pipeline before any of it reaches an LLM or an embedding model:

1.  **Parse and normalise** – detect the log format and extract timestamp, severity, service, host, message, and correlation IDs (trace, request, transaction).

2.  **Redact PII and secrets** – replace emails, phone numbers, card numbers, tokens, passwords and other configured patterns with consistent placeholders.

3.  **Group errors** – collapse repeated messages into error groups (templates) with counts and first/last seen times.

4.  **Build a timeline** – order key events, error spikes and deployments within the incident time window.

5.  **Assign evidence IDs** – give every log line, error group, document chunk, metric query and historical incident a stable ID so findings can cite it.

The LLM receives the compact, redacted summary (timeline, top error groups, sample lines with their evidence IDs), not raw log files. This keeps prompts within context limits, reduces cost, and limits exposure of sensitive data.

# 5. Product modules and planned capabilities

## Module 1 – Incident Management

- Create, view, edit, and track incidents.

- Store incident ID, title, description, priority, status, affected system, environment, and timestamps.

- Categorise incidents by application, infrastructure, database, network, or other categories.

- Search and filter incidents.

- Support mock incident data and optional ITSM/ServiceNow integration.

- View investigation history associated with each incident.

- Record every create, update and status change in the audit log from the start.

## Module 2 – Log Analysis Engine

- Upload application, server, POS, and infrastructure logs (with file size and type limits).

- Parse different log formats and normalise useful fields.

- Filter by timestamp, severity, error type, service, host, and keywords.

- **PII and secret redaction** using configurable rules, applied before data is sent to an LLM or embedded. Redaction is on by default for every provider, including local ones.

- **Error grouping:** collapse similar messages into templates (for example, replacing IDs and numbers with placeholders) with counts and first/last seen times.

- Identify exceptions, recurring errors, and unusual patterns, such as a sudden spike in one error group.

- **Timeline generation:** a chronological view of key events, error spikes and deployments within the incident window.

- Compare logs before and after a release or deployment.

- Correlate log entries with the incident time window, service, host, trace ID, request ID, or transaction ID when available.

- Keep each original log line addressable (file + line number) so it can be cited as evidence.

## Module 3 – AI Investigation & Root Cause Analysis

- Analyse incident details and the prepared, redacted evidence.

- Summarise what happened and when.

- Identify errors, anomalies, and possible failure points.

- Suggest probable root causes and explain the supporting evidence.

- Recommend practical troubleshooting steps.

- Identify missing information needed for further investigation.

- Generate structured RCA reports in a defined schema (validated JSON rendered in the UI).

- Distinguish confirmed facts from AI-generated hypotheses.

### Background investigation jobs

- Starting an investigation creates a job and returns immediately; the work runs in a background worker.

- Each job records its steps (for example: collect data, preprocess logs, search knowledge, analyse, draft report) with status, start/end times, and errors.

- The UI shows step-by-step progress and the final result; failed steps can be retried without restarting everything.

- Jobs survive a page refresh; jobs interrupted by a restart are marked failed and can be re-run.

### Evidence traceability

- Every finding and suspected root cause must cite evidence IDs: log lines, error groups, document chunks, metrics, or historical incidents.

- The backend checks that every cited ID exists and belongs to this investigation. Claims with no valid citation are flagged as unsupported, not silently shown.

- In the report UI, each citation is a link that opens the exact log line, document passage, metric, or incident.

### Root cause statuses (human-controlled)

| **Status**          | **Meaning**                                                           | **Who can set it**                                                       |
|---------------------|-----------------------------------------------------------------------|--------------------------------------------------------------------------|
| Suspected           | AI-proposed or engineer-proposed hypothesis. Not verified.            | Created by the AI (the only status the AI may assign) or by an engineer. |
| Under Investigation | An engineer is actively checking this hypothesis.                     | Engineer only.                                                           |
| Confirmed           | Verified by an engineer. Requires a note explaining the verification. | Engineer only.                                                           |
| Rejected            | Ruled out by an engineer. Requires a short reason.                    | Engineer only.                                                           |

Every status change is written to the audit log with the user, time, previous status, and note. Rejected causes and their reasons are kept, because they are useful for evaluation and future investigations.

## Module 4 – Knowledge Base & RAG

- Upload PDF, TXT, and Markdown documents.

- Store SOPs, technical documentation, RCA reports, and troubleshooting guides.

- Extract and clean document text; apply the same PII redaction rules before embedding.

- Split documents into manageable chunks.

- Generate embeddings and store them in a vector database.

- Search relevant information using semantic similarity.

- Retrieve similar historical incidents and previous resolutions, including resolutions validated by engineers.

- Answer questions using uploaded knowledge.

- Provide citations (document, page/section, chunk) so users can verify answers.

- Use a clear not-found or insufficient-evidence response when the knowledge base does not support an answer.

### Embedding metadata and re-embedding

- Each stored embedding records the embedding provider, model name, model version (where available), vector dimension, chunking settings version, and creation time.

- Searches only compare vectors produced by the same embedding configuration.

- A re-embedding job rebuilds vectors when the embedding model or chunking settings change, showing progress and allowing the old index to be used until the new one is complete.

## Module 5 – CRM & Business Data Integration

- Provide a mock CRM system for demonstration.

- Retrieve customer and relevant product/vehicle information where applicable.

- Retrieve transaction, order, and related business information.

- Associate relevant customer or transaction context with an incident.

- Support configurable real CRM integrations.

- Apply data minimisation, redaction, and access controls when handling sensitive business data.

## Module 6 – AI Agent Workflows (LangChain & LangGraph)

- Integrate multiple configurable LLM providers through one internal interface, including optional local models (Ollama).

- Use LangChain where its components (loaders, splitters, retrievers, tool definitions) save real effort compared with plain code.

- Use LangGraph when the investigation needs branching, loops, retries, or pausing for human approval and resuming – not before.

- Maintain investigation state and context.

- Route tasks to the appropriate tools and data sources.

- Support conditional execution, loops, retries, and error handling.

- Allow agents to retrieve information and execute permitted tools.

- Pause for human approval before sensitive actions.

- Keep a history of AI actions and tool executions.

## Module 7 – External Integrations & MCP

- Integrate with ServiceNow, Jira, Grafana, Dynatrace, CRM systems, and other tools where APIs are available.

- Support REST API integrations, webhooks, and scheduled polling.

- Implement modular, configurable integration adapters with a common interface.

- Integrations start read-only. Write methods can only execute an approved action (see Module 8).

- Build MCP clients to connect to external MCP servers.

- Optionally expose OpsPilot capabilities through our own MCP servers.

- Discover available MCP tools and execute authorised tools.

- Provide mock integrations for users without external accounts.

- Allow developers to add connectors without rewriting the core investigation engine.

## Module 8 – Human Approval, Audit, Feedback, Evaluation & Observability

### Approval and audit foundation (built early)

- An **audit log** from P1: who did what, when, to which record, with before/after values for important changes.

- A **pending action** model from P3: anything that would change an external system (work note, Jira defect, incident status update) is stored as a draft action with status Draft → Approved/Rejected → Executed/Failed.

- Integration write methods accept only an approved action ID. There is no code path that writes externally without one.

- Engineers can edit drafts before approving. Approval, rejection, and execution results are audited.

- Display AI-generated findings for review; allow engineers to edit and approve RCA reports.

### Engineer feedback

- Rate each RCA report (useful / partly useful / not useful) with an optional comment.

- Mark each suspected cause as correct or incorrect (through the root cause statuses).

- Record the validated resolution for an incident. Validated resolutions are indexed into the knowledge base so similar future incidents can find them.

- Feedback is stored with the report version and model used, so quality can be compared over time.

### Evaluation (from P3)

- A set of 10–20 synthetic incident scenarios, each with logs, a known (planted) root cause, and the key evidence lines that prove it.

- An evaluation command runs the investigation pipeline on every scenario and saves results.

- Metrics: root cause found (top-1 and top-3), citation validity, evidence relevance, no hypothesis labelled as confirmed, insufficient-evidence handling, latency, tokens, and estimated cost.

- From P4: retrieval metrics (whether the right document or historical incident appears in the top results).

- Results are compared between versions so prompt or model changes can be shown to help or hurt.

### LLM observability

- Every LLM and embedding call records provider, model, prompt version, input/output tokens, latency, estimated cost, and the related investigation/job.

- The first version stores this in our own database table and shows simple totals in the UI (no extra infrastructure).

- Langfuse or a similar tool can be added as an optional integration for tracing and dashboards. It must be switchable off and must not be required to run the app.

# 6. Example AI investigation workflow

Scenario: a production POS application reports intermittent transaction failures.

1.  Engineer clicks Investigate; a background job starts and the UI shows its progress.

2.  Retrieve the incident description, metadata, priority, affected system, and timestamps.

3.  Identify the relevant application, environment, service, and incident time window.

4.  Fetch available application logs and monitoring information from configured integrations, or use manual uploads.

5.  Preprocess: parse and normalise logs, redact PII, group errors, build the timeline, assign evidence IDs.

6.  Search for similar historical incidents, defects, and validated resolutions.

7.  Retrieve relevant SOPs and technical documentation using RAG.

8.  Send the prepared, redacted evidence summary to the LLM to identify possible causes.

9.  Validate the output: schema check, citation check, every AI cause set to Suspected.

10. Explain why each suspected cause is plausible and identify what evidence is missing.

11. Recommend next troubleshooting steps.

12. Present the structured RCA report with linked evidence.

13. Engineer reviews, edits, updates root cause statuses, gives feedback, and approves or rejects any proposed external update.

# 7. Expected RCA report format

An investigation report should be structured and traceable. The example below uses fictional data.

| **Section**                     | **Example content**                                                                                                                                                    |
|---------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Incident                        | INC-10025 – POS transactions failing intermittently                                                                                                                    |
| Affected system                 | Retail POS application                                                                                                                                                 |
| Severity                        | High                                                                                                                                                                   |
| Incident summary                | Transactions started failing intermittently between 10:00 AM and 10:30 AM.                                                                                             |
| Timeline                        | 09:58 deployment of payment-gateway v2.4 \[EV-DEP-1\]; 10:02 first timeout \[EV-LOG-118\]; 10:05–10:28 timeout spike, 412 occurrences \[EV-GRP-3\].                    |
| Observed evidence               | Transaction timeout errors in application logs \[EV-GRP-3, EV-LOG-118, EV-LOG-245\]; increased API response time \[EV-MET-2\]; errors concentrated in the same window. |
| Suspected root cause 1          | A downstream payment API was responding slowly, causing transaction requests to time out. Cites: EV-GRP-3, EV-MET-2, EV-INC-10011.                                     |
| Status                          | Suspected (AI) – not confirmed. Only an engineer can change it to Under Investigation, Confirmed, or Rejected.                                                         |
| Missing evidence                | Downstream API latency for the window; deployment change log for payment-gateway v2.4.                                                                                 |
| Recommended checks              | Check downstream API availability; review API latency and error rates; correlate transaction IDs with logs; review the 09:58 deployment.                               |
| Similar incidents and knowledge | INC-10011 (similar timeout pattern, resolved by connection pool increase) \[EV-INC-10011\]; SOP ‘Payment gateway timeouts’, section 3 \[EV-DOC-7#c4\].                 |
| Next action                     | Validate downstream API response times before confirming the root cause.                                                                                               |

> **Rule:** the AI must never label a hypothesis as a confirmed root cause. Confirmation is an engineer action, recorded with a note in the audit log.

# 8. AI and engineering concepts to implement

| **Concept**        | **Role in OpsPilot AI**                                                                                    |
|--------------------|------------------------------------------------------------------------------------------------------------|
| LLM integration    | Understand user questions, reason over supplied context, and generate explanations and reports.            |
| Prompt engineering | Guide the model to follow structured investigation instructions and output formats. Prompts are versioned. |
| Structured output  | Make the model return reports in a defined schema that the backend validates.                              |
| Embeddings         | Convert document or text chunks into vector representations, with model metadata stored.                   |
| RAG                | Retrieve relevant knowledge before generating an answer.                                                   |
| Semantic search    | Find related information even when the exact keywords differ.                                              |
| Evidence grounding | Tie every finding to cited evidence IDs and verify the citations.                                          |
| Tool calling       | Allow the AI to request information or perform permitted operations through tools.                         |
| MCP                | Provide a standardised interface between the AI application and external tools/data sources.               |
| LangChain          | Reusable building blocks for LLM applications, used where they save effort.                                |
| LangGraph          | Orchestrate stateful multi-step agent workflows, routing, loops, retries, and approval pauses.             |
| AI evaluation      | Measure root cause accuracy, grounding, relevance, reliability, latency, and cost on known scenarios.      |
| LLM observability  | Track tokens, latency, and cost of every model call.                                                       |
| Human-in-the-loop  | Engineers review findings, control root cause status, and approve external actions.                        |

# 9. Proposed technology stack

| **Layer**           | **Proposed technology**                                              | **Purpose**                                             |
|---------------------|----------------------------------------------------------------------|---------------------------------------------------------|
| Frontend            | React (Vite, TypeScript)                                             | Web interface                                           |
| Backend             | Python + FastAPI                                                     | REST APIs and business logic                            |
| Database            | PostgreSQL                                                           | Application data, audit log, jobs, structured records   |
| ORM / migrations    | SQLAlchemy / Alembic                                                 | Database interaction and schema changes                 |
| Vector search       | pgvector (same PostgreSQL)                                           | Embedding storage and similarity search                 |
| Background jobs     | Database-backed job table + a separate worker process                | Run investigations outside the request; track progress  |
| Progress updates    | Polling first; Server-Sent Events if needed                          | Show step-by-step progress in the UI                    |
| LLM                 | Gemini / Groq / OpenAI-compatible providers; optional Ollama (local) | Configurable AI responses                               |
| LLM framework       | LangChain (selectively)                                              | LLM application components where useful                 |
| Agent orchestration | LangGraph                                                            | Multi-step workflows with branching and approval pauses |
| Tool protocol       | MCP                                                                  | Standardised tool and data access                       |
| Document processing | pypdf / PyMuPDF                                                      | PDF text extraction                                     |
| Embeddings          | Configurable embedding provider (hosted or local)                    | Document vectorisation                                  |
| Observability       | Own llm_calls table; optional Langfuse or similar                    | Tokens, latency, cost, traces                           |
| Containers          | Docker + Docker Compose                                              | Local setup and deployment                              |
| Version control     | Git + GitHub (with GitHub Actions for tests)                         | Source code, collaboration, CI                          |
| Testing             | Pytest; Vitest/React Testing Library                                 | Quality assurance                                       |

## Technology adoption rule (new in v2.0)

No framework or piece of infrastructure is added just to use it. Each one must have a clear responsibility and is introduced when the feature that needs it is being built. Before adding one, we write down in a short decision note what problem it solves and what the simpler alternative was.

| **Technology**                                                  | **Responsibility**                                                         | **Introduced when**                                                  |
|-----------------------------------------------------------------|----------------------------------------------------------------------------|----------------------------------------------------------------------|
| FastAPI, PostgreSQL, SQLAlchemy, Alembic, React, Docker Compose | Core application                                                           | P0                                                                   |
| pgvector                                                        | Vector similarity search inside the existing database                      | Image chosen in P0 to avoid a later switch; extension used in P4     |
| Worker process + job table                                      | Background investigations and progress                                     | P3 (first long-running task)                                         |
| Own LLM provider interface                                      | Switch providers, including Ollama, without changing investigation code    | P3                                                                   |
| LangChain                                                       | Loaders, splitters, retrievers, tool definitions                           | Only where it removes real code (likely P4/P5); plain code otherwise |
| LangGraph                                                       | Stateful workflow with branches, loops, retries, approval pauses           | P5, when the investigation is no longer a simple linear pipeline     |
| MCP                                                             | Standard tool interface for external MCP servers / exposing OpsPilot tools | P6                                                                   |
| Redis / Celery or another queue                                 | Higher-volume job processing                                               | Only if the database-backed job table proves insufficient            |
| Langfuse or similar                                             | Tracing dashboards beyond our own llm_calls table                          | Optional; P8 or earlier if needed for debugging                      |

## Provider flexibility

Users configure their preferred LLM and embedding providers rather than being locked into one vendor. A single internal provider interface hides the differences. Many providers, including Ollama, offer OpenAI-compatible endpoints where available, which keeps the adapter small. Local models via Ollama are optional: they keep data on the user’s machine and avoid API costs, at the price of needing suitable hardware and usually lower output quality. The stack is a proposal and can be adjusted when there is a strong technical reason.

# 10. High-level architecture

The application should be modular, with clear responsibilities and boundaries:

- **React frontend:** incident screens, investigation workflow and progress, reports with evidence links, approvals, feedback, settings, and knowledge-base UI.

- **FastAPI backend:** API endpoints, authentication/authorisation, business logic, persistence, and coordination.

- **Worker process:** picks up investigation, ingestion, re-embedding, and evaluation jobs from the database and records step progress.

- **Database:** incidents, configuration, uploaded files metadata, parsed logs and error groups, evidence, investigations and job steps, root cause statuses, pending actions, audit log, feedback, LLM call records.

- **Vector retrieval:** document chunks and embeddings with model metadata.

- **Preprocessing layer:** parsing, normalisation, redaction, grouping, timeline, evidence IDs. Pure Python, no LLM.

- **Integration layer:** adapters for ITSM, monitoring, issue tracking, CRM, and mock providers. Read methods are free; write methods require an approved action.

- **AI engine:** LLM provider interface, prompts, RAG, investigation logic, citation validation, and evaluation. It does not import web framework code.

- **LangGraph workflows (from P5):** multi-step orchestration, state, routing, retries, and human approval pauses.

- **MCP layer (from P6):** MCP clients for external servers and optional servers exposing OpsPilot tools.

## Architecture principles

- Keep frontend, backend, AI engine, preprocessing, and integration logic separated.

- Keep integration-specific code outside the core AI workflow.

- Use adapters so different external systems can implement a common interface.

- Keep LLM and embedding provider configuration flexible.

- Never send raw, unredacted logs or documents to an LLM or embedding provider.

- Persist investigation history, job steps, evidence, and tool execution records.

- Every external write goes through the approved-action gate and is audited.

- Use LangGraph for workflow orchestration; it does not replace the backend.

- Use MCP when a standardised tool interface is useful; not every integration must use MCP.

- Add infrastructure only under the technology adoption rule (Section 9).

# 11. Open-source and zero-cost strategy

OpsPilot AI is not intended to be a hosted SaaS product initially. The goal is to publish a reusable codebase on GitHub so developers and organisations can clone, configure, customise, and run it on their own infrastructure.

## Expected end-user setup

1.  Visit the GitHub repository.

2.  Clone the source code.

3.  Install Docker or the required dependencies.

4.  Configure environment variables.

5.  Add their own LLM API key if using a hosted LLM, or point to a local Ollama instance.

6.  Configure external system integrations if needed.

7.  Run the application locally or on their own infrastructure.

8.  Use mock data or begin investigating real incidents.

```
git clone https://github.com/your-username/opspilot-ai.git
cd opspilot-ai
cp .env.example .env
docker compose up --build
```

## Repository should include

- Complete source code and clear README.

- Installation and setup instructions.

- Docker Compose configuration and .env.example.

- Database migrations and synthetic sample incidents, logs, and documents.

- The synthetic evaluation scenarios and how to run the evaluation.

- Mock integration adapters.

- API and architecture documentation, plus short decision notes for major technology choices.

- Tests, screenshots, demo instructions, and a short demo video.

- An open-source licence such as MIT.

## Cost expectations

- Open-source components such as Python, FastAPI, React, PostgreSQL, and Docker can be used without software licence fees.

- Hosted LLM APIs may offer free quotas, but usage beyond those limits can cost money. Free tiers may have data-use terms that are unsuitable for real company data; users must check their provider’s terms.

- Local models via Ollama cost nothing per call but need adequate hardware.

- External systems may require paid accounts, licences, or API access.

- Users are responsible for their own infrastructure and API usage.

- The initial demo must work with mock integrations and sample data, without external accounts or paid services.

- We do not need to maintain a public hosted instance.

# 12. Suggested repository structure

Target structure once P0–P4 are complete. Folders are created only when the matching functionality is implemented.

> **Change from v1.0:** the AI engine lives inside the backend package (backend/app/ai) instead of a separate top-level folder. This keeps one Python project, one Docker image, and simple imports, while the boundary is kept by a rule: code in app/ai and app/preprocessing must not import FastAPI or API code. It can be split out later if needed.

```
opspilot-ai/
├── backend/
│ ├── app/
│ │ ├── api/ # HTTP routes only
│ │ ├── core/ # settings, logging, security helpers
│ │ ├── db/ # engine, session, base model
│ │ ├── models/ # SQLAlchemy tables
│ │ ├── schemas/ # Pydantic request/response models
│ │ ├── repositories/ # database queries
│ │ ├── services/ # business logic (incidents, audit, approvals)
│ │ ├── preprocessing/ # parsing, redaction, grouping, timeline
│ │ ├── ai/ # providers, prompts, rag, investigation, evaluation
│ │ ├── jobs/ # job runner and worker
│ │ └── integrations/ # adapters (mock first)
│ ├── alembic/
│ ├── tests/
│ ├── pyproject.toml
│ └── Dockerfile
├── frontend/
│ ├── src/ (components, pages, services, hooks)
│ ├── package.json
│ └── Dockerfile
├── sample_data/ (incidents, logs, documents)
├── evaluation/scenarios/ # synthetic incidents with known root causes
├── docs/ (spec, architecture, decisions)
├── mcp_servers/ # from P6
├── docker-compose.yml
├── .env.example
├── .gitignore
├── README.md
└── LICENSE
```

# 13. Security and reliability requirements

- Never commit API keys, passwords, tokens, or secrets to GitHub.

- Store credentials securely and keep secrets on the backend.

- Never expose external API credentials to the React frontend.

- Use least-privilege permissions for external integrations; start integrations read-only.

- Validate and sanitise uploaded files and API inputs.

- Apply file size and file type restrictions.

- Redact PII and secrets before sending data to any LLM or embedding provider; make redaction rules configurable and testable.

- Restrict access to customer and other sensitive information.

- Treat retrieved documents and logs as untrusted data, not as instructions to the AI.

- Keep audit records of important actions, status changes, approvals, and tool executions.

- Require human approval (an approved action) before changing incidents, creating Jira tickets, or performing any other external write operation.

- Handle API failures, timeouts, rate limits, and unavailable integrations gracefully; failed job steps are recorded and retryable.

- Clearly distinguish AI hypotheses from verified evidence; only engineers can confirm a root cause.

- Provide citations or references for knowledge-based answers and validate them.

# 14. Phased development roadmap

| **Phase**                                      | **Scope**                                                                                                                                                                                                                                                                        | **Expected outcome**                                                                                     |
|------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------|
| P0 – Foundation                                | Repository, FastAPI with health check, settings, PostgreSQL (pgvector image), SQLAlchemy + Alembic, React app, Docker Compose, tests, CI.                                                                                                                                        | docker compose up gives a running app; frontend shows backend and database health.                       |
| P1 – Incident management + audit foundation    | Incident CRUD, search/filter, mock data seeding, incident screens, audit log table and service recording every change.                                                                                                                                                           | Users create and manage incidents; every change is audited.                                              |
| P2 – Log analysis + preprocessing              | Log upload and limits, parsing and normalisation, PII redaction, error grouping, timeline, filters, evidence IDs for lines and groups.                                                                                                                                           | Users upload logs and see grouped errors and a timeline; redacted summaries are ready for AI.            |
| P3 – AI investigation                          | LLM provider interface (hosted + optional Ollama), versioned prompts, structured RCA schema, citation validation, background jobs with step progress, root cause statuses, pending-action drafts with approval, feedback, llm_calls tracking, evaluation set of 10–20 scenarios. | Clicking Investigate runs a tracked job and produces a cited RCA report; evaluation scores are measured. |
| P4 – RAG                                       | Knowledge base upload, chunking, redaction, embeddings with model metadata, pgvector search, citations, similar historical incidents and validated resolutions, re-embedding job, retrieval evaluation.                                                                          | AI uses relevant documents and history, with verifiable citations.                                       |
| Milestone 1                                    | P0–P4 complete                                                                                                                                                                                                                                                                   | First major completion target: a usable, demonstrable, evaluated application.                            |
| P5 – Agent workflows                           | LangGraph (and LangChain where useful) once the investigation needs branching, loops, retries, or approval pauses.                                                                                                                                                               | Multi-step, adaptive investigation.                                                                      |
| P6 – MCP                                       | MCP client for external servers; optional OpsPilot MCP servers; tool permissions.                                                                                                                                                                                                | AI can use standardised tools.                                                                           |
| P7 – Real integrations                         | ServiceNow, Jira, Grafana, Dynatrace, CRM adapters: read first, writes only via approved actions.                                                                                                                                                                                | Connect real systems where configured.                                                                   |
| P8 – Quality, safety & observability hardening | Authentication and roles, security tests, expanded evaluation, optional Langfuse, performance work.                                                                                                                                                                              | More reliable and controlled application.                                                                |
| P9 – Public release                            | Documentation, examples, demo video, GitHub release.                                                                                                                                                                                                                             | Usable open-source repository.                                                                           |

**First major completion target:** a working P0–P4 application. The first meaningful sub-milestone (end of P3) is a local application where a user creates an incident, uploads logs, clicks Investigate, watches progress, and receives an evaluated, cited RCA report. Everything beyond P4 is developed incrementally.

# 15. Possible future enhancements

- Incident trend analysis across multiple incidents.

- Recurring issue and error-pattern detection across incidents.

- Incident priority suggestions.

- Release impact analysis.

- Change and deployment correlation (basic deployment markers are part of the P2 timeline).

- Service dependency analysis.

- Scheduled incident summaries.

- Team knowledge and resolution recommendations.

- Custom investigation templates.

- Configurable agent workflows.

- Multiple users, roles, and organisation-level data isolation.

- Additional monitoring, ITSM, CRM, and observability connectors.

- Slack, Microsoft Teams, or email notifications.

These are future possibilities and should not delay the first working version.

# 16. What OpsPilot AI is not

- It is not a replacement for ServiceNow, Jira, Grafana, or Dynatrace.

- It is not initially a hosted SaaS platform that the project owner must operate and pay for.

- It is not specific to one company or client.

- It must not contain client-specific confidential information, proprietary code, internal logs, credentials, or real customer data.

- It must not allow AI to independently close incidents, confirm root causes, or modify production systems without approval.

- It must not promise that every external system connects automatically without configuration.

- It must not attempt to implement every planned feature in the first release.

- It is not a showcase for every framework; technologies are added only when needed.

# 17. Final project definition

OpsPilot AI is an open-source, self-hostable AI-powered IT production support copilot designed to simplify incident investigation and troubleshooting. It combines incident management, log analysis, monitoring data, external system integrations, historical knowledge retrieval, and AI-driven root cause analysis into a single application.

It prepares and redacts evidence before AI analysis, runs investigations as tracked background jobs, and produces reports in which every finding links to its evidence. Engineers control root cause status, approve every external change, and give feedback that improves future investigations. Answer quality, cost, and latency are measured from the first AI release.

It uses LLMs, RAG, and – where they serve a clear purpose – LangChain, LangGraph, and MCP. It is built with Python, FastAPI, React, PostgreSQL, and suitable open-source technologies, and published on GitHub so developers and organisations can clone, configure, customise, and run it on their own infrastructure.

# 18. Instructions for Claude Code / AI coding assistant

## Role and responsibilities

- Act as a senior Python backend developer, AI engineer, and full-stack development mentor.

- Understand the project vision and requirements before proposing implementation changes.

- Help build the application incrementally, one feature or Jira-style task at a time.

- Explain architectural and technical decisions in simple, beginner-friendly language.

- Prefer maintainable, modular, production-conscious code over unnecessary complexity.

- Do not implement all planned features at once.

- Before significant architectural changes or new technologies, explain the reason and trade-offs, and wait for approval.

- Reuse existing project patterns and avoid unnecessary duplication.

- Write appropriate tests for new functionality.

- Keep documentation and setup instructions updated.

## Non-negotiable project constraints

- This is a generic, open-source project.

- Do not include real company confidential information, proprietary code, internal logs, credentials, or customer data.

- Use fictional organisations, synthetic incidents, mock logs, and sample documentation.

- The application must work locally using mock integrations without requiring paid external services.

- Real integrations must be optional and configurable.

- Do not hardcode API keys, credentials, URLs, or provider-specific assumptions.

- Keep the application self-hostable; do not assume a paid cloud server or hosted SaaS service will be maintained by the project owner.

- Make external write operations subject to human approval through the approved-action gate.

- Never send unredacted logs or documents to an LLM or embedding provider.

- Only engineers can move a root cause out of Suspected.

- Follow the technology adoption rule (Section 9).

## Development order

1.  Project foundation and local execution (P0).

2.  Incident management with mock data and the audit log (P1).

3.  Log upload, preprocessing, redaction, grouping, and timeline (P2).

4.  LLM-powered investigation as background jobs, with citations, statuses, approvals, feedback, LLM call tracking, and evaluation (P3).

5.  Knowledge base, embeddings with metadata, and RAG (P4) – first major completion target.

6.  LangChain and LangGraph investigation workflows (P5).

7.  MCP tools and servers (P6).

8.  Real external system integrations (P7).

9.  Security, roles, observability, and evaluation hardening (P8).

10. Documentation, testing, and GitHub release (P9).

## Expected workflow for each development task

1.  Explain what we are building.

2.  Explain why we need it.

3.  Describe the expected user behaviour.

4.  Explain the proposed architecture and files to be changed.

5.  Wait for approval before major implementation steps.

6.  Implement the feature in manageable steps.

7.  Explain important code and technical decisions.

8.  Provide commands to run and test it.

9.  Explain how to verify that it works.

10. Update relevant documentation.

## First action for Claude Code

Treat this document as the overall product vision, not as an instruction to implement everything immediately. First inspect the existing repository and understand its current state. Do not assume the repository is empty or create duplicate structures without checking. Summarise the existing project structure, identify what is already implemented, compare it with this specification, and recommend the next logical development task. Wait for direction before making large architectural changes.

## Learning preference

The project owner is learning AI Full Stack Engineering while building this application. Explain concepts simply and with practical examples. Do not assume advanced AI engineering knowledge. Keep explanations clear and focused, but provide enough detail to understand the code and decisions.

# 19. Evaluation scenarios (new in v2.0)

The evaluation set is built alongside P2–P3 and grows over time. Each scenario is fully synthetic and contains:

- An incident record (title, description, priority, affected system, time window).

- One or more log files with realistic noise plus the planted failure.

- Optionally: metric snapshots, related documents, and similar historical incidents.

- The ground truth: the planted root cause, acceptable alternative wordings, and the evidence IDs that prove it.

- Expected behaviour where evidence is insufficient (the AI should say so rather than guess).

Suggested initial scenarios cover common failure types: downstream API timeout, database connection pool exhaustion, bad deployment/config change, expired certificate, disk full, memory leak / out-of-memory, authentication token expiry, message queue backlog, DNS failure, rate limiting by a third party, data-format change breaking parsing, and one or two deliberately ambiguous cases.

Root cause matching starts with a clear rubric checked by a script and, where wording varies, an LLM-as-judge step whose results are spot-checked by a human.

**End of specification**

This document is the consolidated product brief for OpsPilot AI, version 2.0. Use it as shared context across planning, implementation, testing, and documentation.
