# 0020. Qdrant for vectors; Postgres keeps everything else

- **Status:** Accepted (decided in `PROJECT_BRIEF.md` section 6; recorded under IIAPP-1).
- **Date:** 2026-12-19
- **Jira:** IIAPP-1 (service added), IIAPP-3 (ingestion), IIAPP-4 (retrieval). Supersedes
  the storage part of [0011](0011-rag-chunking-embeddings-and-pgvector.md) (section 6).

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
  for dense and sparse, then RRF fusion). Embedding providers: see
  [0023](0023-local-embeddings-and-sparse-vectors.md).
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

## As built (IIAPP-3)

- **One collection per embedding configuration**:
  `<QDRANT_COLLECTION_PREFIX>_cfg<id>_<fingerprint>`. Vectors of different models are never
  compared, and a rebuild (OPS-43) fills a new collection while the old one answers. The
  re-embedding job creates the collection; `reembed --cleanup` drops a retired one.
- **One point per chunk**, its ID = `knowledge_chunks.id`. Two named vectors: `dense`
  (cosine) and `sparse` (BM25 term weights, with Qdrant's `IDF` modifier). Payload:
  `source_type`, `source_id`, `chunk_index`, plus the source's metadata: for a document
  `document_id`, `category`, `file_type`, `uploaded_at`; for an incident `incident_id`,
  `service` (redacted), `category`, `environment`, `started_at`. No titles or free text.
  Keyword payload indexes on `source_type` and `source_id`.
- **Order of writes.** Chunks are flushed in Postgres (they need their IDs), vectors are
  upserted to Qdrant, then `embedded_at` is set. Deletes remove the rows, then the points
  (by a `source_type` + `source_id` filter). A search reads IDs and scores from Qdrant and
  the chunks from Postgres, **dropping any point without a chunk**, so a write that was
  rolled back never shows up.
- **Repair:** `python -m app.scripts.reindex` compares the two (stray points deleted,
  chunks without a point re-embedded) and embeds whatever is missing; `--fresh` rebuilds
  everything. Run it once after migration 0032, which dropped the pgvector column.
- **Search** in IIAPP-3 is dense only, so scores stay cosine similarities and the
  evaluation is comparable with the baseline; hybrid fusion and filters come in IIAPP-4.
- **Qdrant down:** `VectorStoreUnavailable`, an HTTP 503 with a clear message (not a 500).
- **Deleting a document** (`DELETE /api/documents/{id}`, admins only) removes its chunks
  and points in every configuration, its pages and its file; audited as
  `document.deleted`.
- **Tests** use `QDRANT_URL=:memory:`, an in-process Qdrant, fresh for every test. The
  evaluation run writes to scratch collections (`<prefix>_eval_...`) dropped at the end,
  because a Qdrant write can't be rolled back with the database transaction.
- The `pgvector` Python package is gone. The database image still has the extension
  (migrations 0017 to 0031 use it); IIAPP-11 can squash them.
