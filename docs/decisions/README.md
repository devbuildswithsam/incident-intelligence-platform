# Decision notes (ADRs)

An **Architecture Decision Record** (ADR) is a short note explaining *why* we
chose something. Code shows *what* we did. Six months later, an ADR explains
why we did it and what we decided not to do.

We write one whenever we add a new framework, a library with a big footprint,
or a piece of infrastructure (see the technology adoption rule in spec
Section 9).

## Index

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-sync-sqlalchemy-with-psycopg.md) | Synchronous SQLAlchemy with the psycopg 3 driver | Accepted |
| [0002](0002-oxlint-instead-of-eslint.md) | oxlint instead of ESLint for the frontend | Accepted |
| [0003](0003-nginx-serves-frontend-in-docker.md) | nginx serves the frontend in Docker | Accepted |
| [0004](0004-audit-log-from-day-one.md) | Audit log from day one, append-only in the database | Accepted |
| [0005](0005-react-router-and-tanstack-query.md) | React Router for pages, TanStack Query for server data | Accepted |
| [0006](0006-react-hook-form-and-zod.md) | React Hook Form and Zod for forms | Accepted |
| [0007](0007-python-multipart-for-uploads.md) | python-multipart for file uploads | Accepted |
| [0008](0008-investigation-pipeline-and-rca-schema.md) | Investigation pipeline, RCA schema and citation rules | Accepted; the provider part superseded by 0019 |
| [0009](0009-postgres-backed-background-jobs.md) | Background jobs in Postgres, not Redis/Celery | Accepted |
| [0010](0010-pyyaml-for-evaluation-ground-truth.md) | PyYAML for the evaluation ground truth | Accepted |
| [0011](0011-rag-chunking-embeddings-and-pgvector.md) | Knowledge base: chunking, embeddings and the pgvector schema | Accepted; the vector storage superseded by 0020 |
| [0012](0012-pypdf-for-pdf-text-extraction.md) | pypdf for PDF text extraction (not PyMuPDF) | Accepted |
| [0013](0013-knowledge-in-investigations.md) | Knowledge base passages and similar incidents inside investigations | Accepted |
| [0014](0014-agent-workflow-orchestration.md) | Agent workflows: extend our job runner or adopt LangGraph | Superseded by 0019 |
| [0015](0015-mcp-client-and-server.md) | MCP: the official SDK, our own trust and permission rules | Accepted |
| [0016](0016-integration-adapters.md) | Integrations: REST adapters behind one interface, mocks first | Accepted |
| [0017](0017-authentication.md) | Authentication: our own users, scrypt passwords, database sessions in a cookie | Partly superseded by 0026 |
| [0018](0018-observability.md) | Observability: request IDs, structured logs, a Prometheus page, optional Langfuse over HTTP | Accepted; the Langfuse part superseded by 0021 |
| [0019](0019-langchain-and-langgraph.md) | LangChain for models and prompts, LangGraph for the investigation workflow | Accepted |
| [0020](0020-qdrant-vector-database.md) | Qdrant for vectors; Postgres keeps everything else | Accepted |
| [0021](0021-langsmith-tracing-and-experiments.md) | LangSmith for tracing, datasets, experiments and feedback | Accepted |
| [0022](0022-ragas-for-rag-evaluation.md) | Ragas for RAG answer quality, next to our own metrics | Accepted |
| [0023](0023-local-embeddings-and-sparse-vectors.md) | Local dense embeddings with FastEmbed; sparse BM25 vectors built in | Accepted |
| [0024](0024-hybrid-retrieval-and-reranking.md) | Hybrid retrieval with RRF; multi-query and re-ranking as measured options | Accepted |
| [0025](0025-investigation-graph-runner.md) | The investigation as a LangGraph graph inside our job system | Accepted |
| [0026](0026-jwt-sign-in-and-permission-matrix.md) | JWT sign-in with refresh rotation, and a permission matrix | Accepted |
| [0027](0027-multi-agent-investigation.md) | Multi-agent investigation: a code supervisor, specialist agents and per-agent tools | Accepted |
| [0028](0028-in-house-guardrails.md) | Guardrails: our own rules, measured, instead of a guardrail library | Accepted |
| [0029](0029-evaluation-gate-and-experiments.md) | One-command evaluation, a CI quality gate and LangSmith experiments | Accepted |
| [0030](0030-squashed-baseline-migration.md) | One baseline migration instead of 36 | Accepted |

## Naming

`NNNN-short-title.md`, numbered in order, for example
`0001-use-uv-for-python-dependencies.md`. Numbers are never reused. If a
decision changes, write a new note and mark the old one **Superseded by NNNN**.

## Template

```markdown
# NNNN. Title

- **Status:** Proposed | Accepted | Superseded by NNNN
- **Date:** YYYY-MM-DD
- **Jira:** IIAPP-<n>

## Context
What problem are we solving? What constraints apply?

## Decision
What did we choose?

## Alternatives considered
The simpler option(s) and why we didn't pick them.

## Consequences
What gets easier, what gets harder, what we must remember.
```
