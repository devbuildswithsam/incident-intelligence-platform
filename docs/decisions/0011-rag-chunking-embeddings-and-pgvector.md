# 0011. Knowledge base: chunking, embeddings and the pgvector schema

- **Status:** Accepted; the vector storage (section 6, the `embedding` column and HNSW
  indexes) is **Superseded by [0020](0020-qdrant-vector-database.md)** (IIAPP-3). Chunking,
  embedding configurations and re-embedding still apply, with Qdrant collections in place of
  HNSW indexes.
- **Date:** 2026-12-04
- **Jira:** OPS-37 (P4 design note; used by OPS-38 to OPS-45)

## Context

P4 adds the knowledge base (spec Module 4): engineers upload SOPs, runbooks
and RCA reports, and the AI searches them, together with past incidents and
validated resolutions, and cites what it used. Several stories build on the
same ideas:

| Story  | Builds                                                              |
| ------ | ------------------------------------------------------------------- |
| OPS-38 | document upload and text extraction (PDF, TXT, Markdown), redaction |
| OPS-39 | chunking, the embedding providers and the pgvector tables            |
| OPS-40 | semantic search and Q&A with citations                              |
| OPS-41 | similar incidents and validated resolutions search                  |
| OPS-42 | a "search knowledge" step inside investigations                     |
| OPS-43 | the re-embedding job                                                |
| OPS-44 | the knowledge base UI                                               |
| OPS-45 | retrieval evaluation (recall@k)                                     |

This note fixes the shared parts first: how text is cut into chunks, which
embedding providers we support and which is the default, how vectors are
stored, and what happens when the model changes.

Constraints (spec Module 4, "Embedding metadata and re-embedding", and CLAUDE.md):

- the app must run locally with **no paid service and no download**, and CI has no network models
- **never send unredacted** documents to an embedding provider
- documents are **untrusted data**, never instructions
- every stored vector records its provider, model, model version, dimension, chunking settings version and creation time
- searches only compare vectors made by the **same embedding configuration**
- a model or chunking change triggers re-embedding, and the **old index keeps working until the new one is complete**

Some words used below:

- **Chunk:** a short piece of a document (a few paragraphs). We search chunks, not whole documents, so the answer can cite the exact part.
- **Embedding:** a list of numbers (a vector) that represents a chunk's meaning. Texts with similar meaning get vectors that point in a similar direction.
- **Dimension:** how many numbers are in each vector (for example 384 or 768). It depends on the model.
- **Cosine similarity:** a score for "how similar is the direction of two vectors", from -1 to 1.
- **HNSW:** a type of index that finds the nearest vectors quickly without comparing every one.

## Decision

### 1. Chunking: plain Python, heading-aware, measured in characters

Redaction runs **before** chunking (OPS-38), on the whole extracted text, so
every stored chunk is already redacted. The chunker (OPS-39) then works like
this:

1. **Split into sections.**
   - **Markdown:** at each heading (`#` to `######`). Each section remembers its **heading path**, for example `Payment gateway runbook > Restart > Checks`. Headings inside fenced code blocks don't count.
   - **PDF:** one section per page, so a chunk never spans two pages and the citation can say "page 3".
   - **TXT:** the whole file is one section.
2. **Split each section into blocks:** paragraphs (separated by blank lines). A fenced code block stays one block, so a command isn't cut in half.
3. **Pack blocks into chunks** of at most `CHUNK_SIZE_CHARS` (default **1200 characters, about 300 tokens**). A block that is bigger on its own is split at sentence ends, and if that isn't enough, at the size limit.
4. **Overlap:** each chunk starts with the last `CHUNK_OVERLAP_CHARS` (default **200**) of the previous chunk *in the same section*, cut at a word boundary. The overlap keeps a sentence that crosses the cut findable from both sides. It never crosses a heading or a page.
5. A heading with no text under it gets no chunk of its own, so we don't store empty chunks. When the next heading is nested under it, its title still appears in that section's heading path. (OPS-39: simpler than merging text across sections.)

Each chunk stores its text, its position (`chunk_index`), the heading path or
page number, and the character offsets in the redacted document. The text
that is **embedded** is `heading path + text`, because the heading often says
what the paragraph is about ("Restart > Checks"). The text that is **shown and
cited** is the chunk itself.

**Why characters, not tokens?** Counting tokens needs the model's tokenizer
(another dependency, and it differs per model). Characters are simple and
predictable, and the evidence summary already uses "about 4 characters per
token" (P2). 1200 characters is far below the input limit of every model we
target (nomic-embed-text: 2048+ tokens), and small enough that one chunk is
about one idea.

The chunking rules have a code version, `CHUNKING_STRATEGY_VERSION`
(`md-headings-v1`, in `backend/app/core/config.py`). Change it whenever the
chunker's behaviour changes. Together with the size and overlap it forms the
**chunking version**, for example `md-headings-v1:1200:200`.

### 2. No LangChain

LangChain's `MarkdownHeaderTextSplitter` and `RecursiveCharacterTextSplitter`
do most of step 1 to 4. But:

- They would save us about 100–150 lines of plain Python, which is easy to write and to test.
- They would add `langchain-text-splitters` and `langchain-core` plus their dependencies (`langsmith`, `tenacity`, `jsonpatch`, ...), and LangChain's APIs change often.
- We need control over details they don't do our way: no overlap across headings or pages, fenced code blocks kept whole, PDF page numbers and character offsets for citations.
- LangChain's document loaders don't help either: we still need a PDF library underneath (chosen in OPS-38), and the loaders hide the page/offset information we cite.

So the chunker is plain Python in `app/preprocessing/` (OPS-39), with unit
tests for each rule above. We can revisit this if we ever need many more
file formats.

### 3. Embedding providers: a local mock by default, one OpenAI-compatible adapter

The same pattern as the LLM provider (ADR 0008): an `EmbeddingProvider`
interface in `app/ai/` (OPS-39), and the provider is a setting.

| `EMBEDDING_PROVIDER`     | What it is                                                                                     | Needs                     |
| ------------------------ | ---------------------------------------------------------------------------------------------- | ------------------------- |
| `mock` (default)         | A deterministic **hashing embedder** built into the code: no download, no network, no key      | nothing                   |
| `openai_compatible`      | Any API with an OpenAI-style `POST /embeddings` endpoint                                        | base URL, model, maybe a key |

**The mock** turns text into lowercase words, hashes each word (and each pair
of neighbouring words) into one of `EMBEDDING_DIMENSION` slots with `+1` or
`-1`, and normalises the vector to length 1. Texts that share words get
similar vectors. It doesn't understand meaning ("restart" and "reboot" are
unrelated to it), but it is:

- the same on every machine and every run, so tests can check exact results
- fast, and works offline and in CI
- good enough to try the whole RAG flow locally and to test that retrieval, citations and re-embedding work

**OpenAI-compatible** covers the realistic options with one adapter:

| Option                    | `EMBEDDING_BASE_URL`                                      | `EMBEDDING_MODEL`            | `EMBEDDING_DIMENSION` | Key |
| ------------------------- | --------------------------------------------------------- | ---------------------------- | --------------------- | --- |
| Ollama (local, free)      | `http://localhost:11434/v1`                               | `nomic-embed-text`           | 768                   | no  |
| Ollama (local, smaller)   | `http://localhost:11434/v1`                               | `all-minilm`                 | 384                   | no  |
| Gemini (hosted free tier) | `https://generativelanguage.googleapis.com/v1beta/openai` | `text-embedding-004`         | 768                   | yes |
| OpenAI (hosted, paid)     | `https://api.openai.com/v1`                               | `text-embedding-3-small`     | 1536                  | yes |

Hosted model names and sizes change over time: check the provider's
documentation before using one.

The **recommended real setup** is Ollama with `nomic-embed-text`: local, free,
and nothing leaves the machine. It is not the default only because it needs a
download, and CI and a fresh checkout must work without one.

`EMBEDDING_DIMENSION` must match what the model returns. The adapter checks
the length of every vector it gets and fails with a clear message when it
doesn't match. The limit is 2000, because pgvector's HNSW index supports at
most 2000 dimensions. Models with bigger vectors can usually be asked for
fewer (OpenAI's `dimensions` parameter).

`EMBEDDING_MODEL_VERSION` is optional: hosted APIs rarely report one. Set it
by hand (for example to the Ollama model digest) if you want a silent model
update to trigger re-embedding.

Only redacted text is ever sent, chunks and search queries alike. Embedding
calls are recorded in `llm_calls` **once per API call (batch)**, not once per
chunk (there can be thousands of chunks), with purpose `embedding`, the
provider, model, input tokens when reported, latency, attempts and the job.
The ingestion and re-embedding jobs also show counts in their step messages.
(Updated in OPS-39: the story asks for embedding calls in `llm_calls`, and one
row per batch keeps that table small.)

### 4. The embedding configuration and its fingerprint

An **embedding configuration** is everything that changes the vectors:

| Part              | Example (default)                       |
| ----------------- | --------------------------------------- |
| provider          | `mock` (or the API host, e.g. `localhost`) |
| model             | `mock-hash`                             |
| model version     | `1`                                     |
| dimension         | `384`                                   |
| chunking version  | `md-headings-v1:1200:200`               |

Its **fingerprint** is the first 16 hex characters of a SHA-256 hash of those
five parts. `Settings.embedding_fingerprint` computes it from the settings, so
it is the same everywhere (API, worker, tests). If any part changes, the
fingerprint changes. Vectors with different fingerprints are never compared.

### 5. Tables (built in OPS-39)

**`embedding_configs`**: one row per fingerprint ever used.

| Column                                       | Notes                                                             |
| -------------------------------------------- | ----------------------------------------------------------------- |
| `id`                                         | primary key                                                       |
| `fingerprint`                                | unique                                                            |
| `provider`, `base_url`, `model`, `model_version` | so the embedder for an old configuration can be rebuilt (no key is stored) |
| `dimension`, `chunking_version`              |                                                                   |
| `status`                                     | `building` → `active` → `retired`. At most one `active` row.     |
| `created_at`, `activated_at`, `retired_at`   |                                                                   |

**`knowledge_chunks`**: one row per chunk **per configuration**.

| Column                         | Notes                                                                     |
| ------------------------------ | ------------------------------------------------------------------------- |
| `id`                           | primary key                                                               |
| `embedding_config_id`          | which configuration made this row                                         |
| `source_type`, `source_id`     | `document`, `incident` or `resolution` (OPS-41), and that row's ID         |
| `content_hash`                 | SHA-256 of what was embedded (OPS-41, incident profiles; NULL for documents) |
| `chunk_index`                  | position inside the source                                                |
| `section`, `page`              | heading path or page number, for citations                                |
| `char_start`, `char_end`       | where the chunk is in its page's redacted text (`document_pages.text`)    |
| `text`                         | the redacted chunk text                                                   |
| `embedding`                    | `vector` (pgvector), **no fixed dimension**: see below                    |
| `created_at`                   |                                                                           |

Unique on `(embedding_config_id, source_type, source_id, chunk_index)`.

The chunk text is stored again for each configuration. That costs a little
space, but each configuration is a complete, independent index: a chunk size
change can't leave old vectors pointing at new chunks. The evidence ID of a
chunk (for citations, spec "Assign evidence IDs") is built from the source and
`chunk_index`, for example `EV-DOC-12#c3` (chunk 3 of document 12, counted
from 0; the format was fixed in OPS-40, following the spec's example). An investigation saves the text it
cited, so old reports stay readable after re-embedding.

Documents, incidents and validated resolutions share one table, so there is
one search path. Incidents and resolutions are short: usually one chunk each.

### 6. Vector column and index: unconstrained `vector` plus one HNSW index per configuration

> **Superseded by [0020](0020-qdrant-vector-database.md) (IIAPP-3).** Vectors now live in
> Qdrant, one collection per configuration; migration 0032 dropped this column and the
> indexes. Kept below as history.

Different models have different dimensions, and during re-embedding the old
and the new vectors live side by side. So:

- The column is plain `vector`, with no dimension, so any configuration fits in the same table.
- An HNSW index needs a fixed dimension. So each configuration gets its own **partial expression index**, created when the configuration is registered:

  ```sql
  CREATE INDEX ix_knowledge_chunks_hnsw_cfg_7
    ON knowledge_chunks
    USING hnsw ((embedding::vector(768)) vector_cosine_ops)
    WHERE embedding_config_id = 7;
  ```

- A search uses the same expression and filter, so Postgres can use that index:

  ```sql
  SELECT id, text, 1 - (embedding::vector(768) <=> :query) AS score
  FROM knowledge_chunks
  WHERE embedding_config_id = 7
  ORDER BY embedding::vector(768) <=> :query
  LIMIT :top_k;
  ```

- When a configuration is retired, its rows and its index are dropped.

We use **cosine distance** (`<=>`), and all vectors are normalised to length 1.
At our size (thousands of chunks), a plain scan would also be fast. HNSW is
there so the design still works with much more data, and it needs no
training step (unlike IVFFlat, which needs data before the index is built).

The `pgvector` Python package (small; it adds the SQLAlchemy `Vector` type and
the psycopg adapter) is added in OPS-39 under this decision. The database
image (`pgvector/pgvector:pg16`) already has the extension; the OPS-39
migration runs `CREATE EXTENSION IF NOT EXISTS vector`.

### 7. Re-embedding when the model or chunking changes

1. When the API or the worker starts, it compares the fingerprint from the settings with the `active` configuration and logs a **warning** if they differ (with the command to run). It doesn't start the rebuild itself (changed in OPS-43, see below).
2. The first time new content is indexed with new settings (or the rebuild is started), a row with that fingerprint is added with status `building`, with its index. With no `active` configuration yet (first start), an empty knowledge base is switched to `active` at once.
3. The `reembed` job (OPS-43) goes through every document and incident, chunks and embeds it with the new configuration, and records progress as job steps ("3 of 4 documents (2 embedded, 1 already done)"). It is safe to restart: sources that are already complete in the new configuration are skipped.
4. **While it runs, searches keep using the `active` configuration.** The query is embedded with the old configuration's provider and model, rebuilt from its `embedding_configs` row (the API key still comes from the settings). This works whenever the old provider can still be reached, for example after changing the chunk size, switching from the mock to Ollama, or changing Ollama models.
5. New uploads during the rebuild are embedded with **both** the `active` and the `building` configuration, so neither index misses them.
6. When the job is done, one transaction marks the new configuration `active` and the old one `retired`. A later cleanup drops the retired rows and index.
7. If the old configuration's embedder can't be rebuilt (for example a different hosted provider whose key is gone), search answers "the knowledge base is being re-indexed" until the switch. It never compares vectors from different configurations.

#### As built (OPS-43)

- **Started explicitly, not at startup.** A rebuild re-embeds everything and
  may call a paid API, so starting the API never kicks it off. The startup
  check only logs; you run `python -m app.scripts.reembed --start` (runs the
  job in that process and prints each step) or `POST /api/knowledge/reembed`
  (queues it for the worker). `GET /api/knowledge/reembed` and the CLI without
  arguments show the status. One `reembed` job at a time.
- **Job steps:** `prepare` (revive a retired target, create its HNSW index if
  missing, retire other `building` configurations the settings moved away
  from), `documents`, `incidents`, `switch`. The payload holds the target
  configuration's ID, so the job doesn't depend on the worker's own settings;
  every embedder is rebuilt from its configuration row.
- **No gap: dual writes *and* a final check.** We do both options from
  step 5. `KnowledgeIndexService.index_configs()` is the current configuration
  plus, during a rebuild, the active one: document ingestion (`chunk` and
  `embed` steps) and incident profiles (`embed_incident`) write to each. If the
  old embedder fails there, only the new index gets the item (logged); the job
  doesn't fail. Dual writes alone could still miss something written by a
  process that had the old settings, so the `switch` step first lists every
  document and incident that the active index can find but the new one can't
  (or only partly), embeds those, and then, with both configuration rows
  locked (`SELECT ... FOR UPDATE`), checks again and flips both statuses in
  one transaction. If something keeps arriving, it goes round again (at most
  three times) and otherwise fails without switching: the job can be retried.
- **Documents are re-chunked from `document_pages`** (already redacted), never
  from the raw files, with the target's own chunk sizes, read from its
  `chunking_version` (`md-headings-v1:800:200`). So during a rebuild the
  active configuration also gets new uploads chunked with *its* sizes.
- **Incidents** get their profile rebuilt from the current data
  (`IncidentIndexService.embed_into`); the hash check skips unchanged ones.
- **Statuses:** `building → active → retired`. A retired configuration that
  the settings point to again (switching back) is rebuilt from scratch: its
  old rows are deleted in `prepare` because they may be out of date.
- **Cleanup:** `python -m app.scripts.reembed --cleanup [--config-id N]`
  deletes the chunks of retired configurations and drops their HNSW index. It
  refuses an `active` or `building` configuration. The `embedding_configs`
  row stays, for the audit trail and to keep its ID if it is used again.
- **Audited:** `embedding_config.rebuild_started`, `.revived`, `.abandoned`,
  `.retired`, `.activated` and `.cleaned_up`, each with the job ID.
- **Tests** use two fake models: the mock at 384 and at 128 dimensions. They
  search after every step and check that results come from the old index
  until the switch and from the new one after it, plus dual writes, the
  catch-up, a failed job and its retry, cleanup, switching back and the CLI.

### 8. Search and questions (added in OPS-40)

- `POST /api/knowledge/search` embeds the (redacted) query with the **active**
  configuration's embedder and runs the query from section 6. A test checks
  with `EXPLAIN` that the configuration's HNSW index can serve it. With only a
  few dozen chunks Postgres prefers a btree scan plus a sort, which is just as
  fast at that size; the test switches table scans and sorts off to prove the
  index matches.
- **Relevance check.** A chunk is used to answer only if (1) its score is at
  least `RAG_MIN_SCORE` **and** (2) it contains at least
  `RAG_MIN_KEYWORD_COVERAGE` of the question's *content words* (filler words
  such as "how" or "the" left out). If none passes, `/ask` answers
  "insufficient evidence in the knowledge base" **without calling the LLM**.
  Why two checks: with the mock embedder a score alone can't tell on-topic
  from off-topic. Measured on the four sample documents, on-topic questions
  scored 0.09 to 0.41 and off-topic ones up to 0.17 (hash collisions with a
  short question are noise). Keyword coverage separates them: 12 of 14
  on-topic questions pass with the defaults, 0 of 14 off-topic ones. A real
  model gives meaningful scores but matches synonyms, so with one set the
  coverage to 0 and tune the score (start near 0.5; `/search` shows scores).
- **The mock embeds a question without its filler words.** Those words are in
  every chunk, so they made every chunk look similar to every question. Only
  the query vector changes, so stored vectors and the fingerprint don't. The
  embedder interface gained `embed_query(text)` for this (the OpenAI-compatible
  adapter simply embeds the text).
- `POST /api/knowledge/ask` sends only the relevant chunks to the LLM, fenced
  as untrusted `<source>` blocks (prompt `kb_answer_v1`), and asks for JSON
  (`answer`, `evidence_ids`, `insufficient_evidence`). Like investigations: one
  repair call if the JSON is invalid; then the P3 citation rule
  (`split_citations`): only IDs of passages the model was shown count. An
  answer with no valid citation is kept but marked `unsupported`, with a
  warning. The model can also answer `insufficient_evidence` itself.
- During a pending rebuild (section 7, step 4) the active index answers. If
  its embedder can't be rebuilt or reached, both endpoints answer
  `reindexing`. If the active configuration *is* the current one and its
  embedder fails, the API answers 503.

### 9. Similar incidents (added in OPS-41)

- **One profile per incident.** Each incident is one `knowledge_chunks` row
  (`source_type = incident`, `chunk_index = 0`): a short, deterministic text
  built from its title, system and category, description, top 5 error
  templates, the engineer-**confirmed** root cause and the **validated**
  resolution (`app/evidence/incident_profile.py`), redacted and clipped so it
  is always one chunk. Not the INC- code, status, priority or dates: they say
  nothing about what went wrong. The validated resolution is part of its
  incident's profile, so the `resolution` source type stays unused for now.
- **What is embedded** is the profile without its labels ("System:",
  "Confirmed root cause:") and without filler words. Measured on the 15
  sample incidents with the mock: with labels and filler words, unrelated
  incidents scored up to 0.35 and the incidents with a resolution clustered
  only because they share the labels; without them the POS timeout incident
  (INC-10025) finds the past payment gateway timeout incident (INC-10011)
  first, at 0.16. Both sides (the stored profiles and the incident being
  compared) are embedded the same way, as documents.
- **Re-embedding on change.** `knowledge_chunks.content_hash` (new column,
  migration 0018) holds a SHA-256 of the profile version, the text and the
  embedded text. The services that change an incident's facts (incident
  create/update, a parsed log upload, a root cause confirmed or un-confirmed,
  the validated resolution saved) queue an `embed_incident` job after their
  commit, unless one is already waiting for that incident. The job rebuilds
  the profile from the current data and calls the provider only if the hash
  changed. `python -m app.scripts.embed_incidents` does the same for every
  incident (the backfill). `SIMILAR_INCIDENTS_AUTO_EMBED=false` turns the
  jobs off (the tests do, except the similar-incidents tests).
- **Search.** `GET /api/incidents/{id}/similar` builds the incident's profile
  now. If its stored vector in the **active** configuration has the same
  hash it is reused; otherwise the profile is embedded with that
  configuration's embedder (`llm_calls` purpose `similar_incidents_query`).
  Then the same repository query as knowledge search (section 6), limited to
  `source_type = incident`, fetches `4 × (top_k + 1)` candidates, and the
  incident itself is dropped. Same `reindexing` / 503 behaviour as section 8.
- **Ranking.** Incidents below `SIMILAR_INCIDENTS_MIN_SCORE` are dropped; the
  rest are ranked by `similarity + SIMILAR_INCIDENTS_RESOLUTION_BOOST` when
  the incident has a validated resolution (ties: higher similarity, then the
  newer incident). The boost is a small, documented nudge: among about equally
  similar incidents, the one that says how it was fixed is more useful.
- **No keyword-coverage check here**, unlike knowledge questions. Both sides
  are whole incident profiles, not a short question, so a score is less noisy,
  and two incidents with the same cause are often told in different words
  (a "timeout" one day, "timed out" the next). The minimum score alone filters
  out the clearly unrelated ones.
- **Evidence ID `EV-INC-<number>`**, the number of the INC- code, as in the
  spec's example (`EV-INC-10011` for INC-10011). `GET /api/evidence/EV-INC-…`
  answers `kind: "incident"` with the `incident_id`.

### 10. Inside investigations (added in OPS-42)

Investigations use both searches through two job steps, with their own
relevance rules (no keyword check for passages, stricter floors) and a share
of the evidence size limit. See [ADR 0013](0013-knowledge-in-investigations.md).

### 11. The defaults, measured (added in OPS-45)

The defaults above were picked by reasoning. OPS-45 measured them: the
evaluation scenarios now say which sample documents (and sections) and which
past incidents a good search finds, and the evaluation runner scores the
investigation's own searches with recall@3, recall@5, MRR, recall after the
floors and noise (irrelevant items that get through). Full method and all
numbers: [docs/evaluation.md](../evaluation.md#retrieval-metrics-recallk-and-mrr-ops-45).

Results with the **mock embedder** (16 scenarios; 3 count per level after
the leakage guard), section level unless noted:

| Settings | Section recall@3 | Section MRR | Section recall after floors | Noise: documents | Noise: incidents |
|---|---|---|---|---|---|
| **Defaults** (1200/200, dim 384, floors 0.15 / 0.16) | 67% | 0.83 | 67% | 0.06 | 0.06 |
| Chunks 800/150 | 67% | 0.83 | 67% | 0.13 | 0.06 |
| Chunks 500/100 | 56% | 1.00 | 56% | 0.31 | 0.06 |
| Chunks 2000/300 | 67% | 0.83 | 67% | 0.06 | 0.06 |
| Mock dimension 128 | 67% | 0.78 | 67% | 1.25 | 1.50 |
| Mock dimension 768 | 56% | 1.00 | 56% | 0.00 | 0.06 |
| Passage floor 0.10 / 0.20 | 67% / 67% | 0.83 | 67% / 22% | 0.63 / 0.00 | 0.06 |
| Incident floor 0.12 / 0.20 | 67% | 0.83 | 67% | 0.06 | 0.63 / 0.00 |

Document-level and similar-incident recall@3/@5 were 100% with MRR 1.00 in
every setting (except incident MRR 0.83 at dimension 128).

**Decision: keep every default.**

- **1200/200 characters:** the sample sections are shorter than 1200, so
  each section is one chunk; smaller chunks only split sections into
  near-duplicates (noise 0.06 → 0.13 at 800, 0.31 and lower recall@3 at
  500), larger ones change nothing.
- **Dimension 384 (mock):** 128 causes word collisions (20× the noise, lower
  MRR); 768 trades the little noise for lower section recall@3. No clear win.
- **Floor 0.15 for passages:** 0.10 lets 10× more noise in for no recall;
  0.20 loses two thirds of the relevant sections.
- **Floor 0.16 for incidents:** 0.12 lets 10× more noise in. 0.20 looks
  better here (no noise, nothing lost), but the relevant INC-10025 in
  scenario 05 scores 0.21, 0.01 above it: on 3 counted scenarios that is
  not evidence. Revisit with more sample incidents.

Since nothing changed, no re-embedding is needed.

**Limits.** The corpus is small (4 documents, 15 incidents), so the
document level saturates at 100% and only the section level and the noise
tell settings apart. The mock embedder is lexical (word hashing): these
numbers show the measuring works and which way each knob moves, not how a
real model ranks. With a real embedding model, run
`uv run python -m app.ai.evaluation.run --configured-embedder` (it builds
the evaluation corpus with your `EMBEDDING_*` settings) and re-tune the
floors, which are on the mock's scale.

## Settings (added in OPS-37)

| Setting                        | Default   | Meaning                                                      |
| ------------------------------ | --------- | ------------------------------------------------------------ |
| `EMBEDDING_PROVIDER`           | `mock`    | `mock` or `openai_compatible`                                |
| `EMBEDDING_BASE_URL`           | (none)    | required for `openai_compatible`                             |
| `EMBEDDING_MODEL`              | (none)    | required for `openai_compatible`; the mock is `mock-hash`    |
| `EMBEDDING_MODEL_VERSION`      | (none)    | optional; the mock is `1`                                    |
| `EMBEDDING_API_KEY`            | (none)    | hosted providers only; never logged                          |
| `EMBEDDING_DIMENSION`          | `384`     | must match the model; 8 to 2000                              |
| `EMBEDDING_BATCH_SIZE`         | `32`      | chunks per API call                                          |
| `EMBEDDING_TIMEOUT_SECONDS`    | `30`      |                                                              |
| `EMBEDDING_MAX_RETRIES`        | `2`       | extra attempts after a rate limit, server error or timeout   |
| `CHUNK_SIZE_CHARS`             | `1200`    | 200 to 8000                                                  |
| `CHUNK_OVERLAP_CHARS`          | `200`     | 0 to 2000, and less than half the chunk size                 |
| `RAG_TOP_K`                    | `5`       | chunks returned by a search                                  |
| `RAG_MIN_SCORE`                | `0.08`    | OPS-40: lowest cosine score a chunk needs to be used         |
| `RAG_MIN_KEYWORD_COVERAGE`     | `0.6`     | OPS-40: share of the question's content words a chunk needs  |
| `SIMILAR_INCIDENTS_TOP_K`      | `5`       | OPS-41: similar incidents returned (1 to 20)                 |
| `SIMILAR_INCIDENTS_MIN_SCORE`  | `0.05`    | OPS-41: lowest cosine similarity listed (mock scale; ~0.5 with a real model) |
| `SIMILAR_INCIDENTS_RESOLUTION_BOOST` | `0.05` | OPS-41: added to the score of an incident with a validated resolution |
| `SIMILAR_INCIDENTS_AUTO_EMBED` | `true`    | OPS-41: queue `embed_incident` jobs when an incident changes |

Settings are checked at startup: `openai_compatible` without a base URL or
model, or an overlap that is too big, stops the app with a clear message.

## Alternatives considered

- **LangChain splitters and loaders:** see section 2.
- **A fixed `vector(384)` column:** the simplest schema, but every model with another dimension would need a migration, and the old and new index couldn't live side by side during re-embedding.
- **One table per configuration** (`chunks_cfg_7`, ...): fixed dimensions everywhere, but tables created at run time are hard to migrate and query with SQLAlchemy. One table with partial indexes gives the same speed.
- **Separate `chunks` and `embeddings` tables** (store each chunk's text once): less duplicated text, but a chunking change would have to keep two sets of chunks anyway, and every search needs a join. Not worth it at our size.
- **A local model as the default** (for example `sentence-transformers`): real semantic search out of the box, but it pulls in PyTorch (hundreds of MB) and a model download, which breaks "works offline and in CI". Ollama gives the same quality as an opt-in, outside our Python dependencies.
- **A separate vector database** (Qdrant, Chroma, ...): one more service to run. pgvector keeps vectors next to the documents and incidents, in the same transactions and backups (spec Section 9).
- **IVFFlat instead of HNSW:** smaller and faster to build, but it needs existing data to train its lists and gets worse as data is added. HNSW works from an empty table.

## Consequences

- Fresh checkouts, tests and CI work with no model at all. Search quality with the mock is only keyword-level; use Ollama for real results.
- Changing any embedding or chunking setting is safe: it triggers a rebuild, and the old index answers until the new one is ready.
- The SQL for vector search is a little unusual (`embedding::vector(N)` in both the index and the query). It lives in one repository function, with a test that checks the index is used.
- Re-embedding temporarily doubles the knowledge table's size.
- Whoever changes the chunker's behaviour must bump `CHUNKING_STRATEGY_VERSION`.
