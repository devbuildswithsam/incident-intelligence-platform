# 0020. Qdrant for vectors; Postgres keeps everything else

- **Status:** Accepted (decided in `PROJECT_BRIEF.md` section 6; recorded under IIAPP-1).
- **Date:** 2026-12-19
- **Jira:** IIAPP-1 (service added), IIAPP-3 (ingestion), IIAPP-4 (retrieval). Will supersede
  the storage part of [0011](0011-rag-chunking-embeddings-and-pgvector.md) when IIAPP-3 lands.

## Context

v1 stores vectors in Postgres with pgvector and searches with cosine similarity only
(ADR 0011). That kept v1 to one database. Incident Intelligence needs **hybrid
search** (dense vectors + sparse/BM25 vectors with fusion), payload filters (document
type, service, incident, dates) and room for re-ranking. pgvector can do dense search
well, but sparse vectors, fusion and filtered hybrid queries would be our own SQL.

## Decision

- Add **Qdrant** as one Docker service (`qdrant/qdrant`, pinned version), with a named
  volume for its data, a healthcheck, and its HTTP port bound to `127.0.0.1` only.
- **Postgres stays the source of truth** for documents, chunks' text, incidents, jobs,
  audit and the LangGraph checkpointer. **Qdrant holds only vectors + payload** (ids
  and metadata needed for filtering and citations). Every create / update / delete in
  Postgres is mirrored to Qdrant (IIAPP-3), and a re-index script rebuilds Qdrant from
  Postgres at any time.
- Client: `qdrant-client` 1.20+ with the Query API (`query_points` with `Prefetch`
  for dense and sparse, then RRF fusion). Embeddings computed locally with FastEmbed
  (decided in IIAPP-3).
- Settings: `QDRANT_URL`, `QDRANT_API_KEY` (empty locally), `QDRANT_COLLECTION_PREFIX`,
  `QDRANT_TIMEOUT_SECONDS`.

Things to remember (checked 2026-12-19): qdrant-client 1.20 **removed** `search()`,
`recommend()`, `upload_records()` and the old FastEmbed helpers `add()` / `query()`.
Older tutorials use them; we use `query_points`, `upsert` and `delete` with a
`FilterSelector`.

## Alternatives considered

- **Stay on pgvector.** One fewer container and no sync problem. But hybrid search,
  sparse vectors and fusion would be hand-written SQL, and the brief asks for a
  dedicated vector database as used in enterprise RAG.
- **Chroma / LanceDB (embedded).** Lighter, no extra container, but weaker hybrid
  search and filtering, and an embedded store is shared badly between the API, the
  worker and the MCP server containers.
- **Weaviate / Milvus / Elasticsearch.** Capable, but heavier to run on a laptop with
  limited RAM.

## Consequences

- One more container (Qdrant is light: tens of MB of RAM for our data).
- Two stores must stay in sync: deletes and re-embeds go through one service that
  updates both, and tests check that deleting a document removes its vectors.
- Only **redacted** text is embedded, as before; payloads carry ids and metadata, not
  raw log lines.
