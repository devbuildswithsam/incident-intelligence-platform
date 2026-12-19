# 0024. Hybrid retrieval with RRF; multi-query and re-ranking as measured options

- **Status:** Accepted
- **Date:** 2026-12-19
- **Jira:** IIAPP-4

## Context

IIAPP-3 stores a dense and a sparse (BM25) vector for every chunk in Qdrant (ADR 0020,
ADR 0023), but searches only used the dense one. The brief asks for hybrid search with
fusion, query rewriting or multi-query, a local re-ranker and metadata filters. Each
must be measured (hit rate@k, MRR, nDCG@k) in an ablation, and retrieval must stay equal
to or better than the v1 baseline.

## Decision

- **Hybrid search, on by default** (`RETRIEVAL_MODE=hybrid`). One Qdrant `query_points`
  call fuses two `Prefetch` lists (dense and sparse, `RETRIEVAL_CANDIDATES` each) with
  **Reciprocal Rank Fusion**. RRF only uses ranks, so lists with different score scales
  merge fairly. Similar-incident search uses the same query: the stored profile vector
  plus the profile's words.
- **Scores stay cosine.** Fusion and re-ranking decide the **order**. The score of each
  hit is still its cosine similarity, computed from the dense vectors Qdrant returns
  with the fused query (no extra call). `RAG_MIN_SCORE`, the investigation floors, the
  UI and the evaluation keep their meaning.
- **Multi-query, opt-in** (`RETRIEVAL_MULTI_QUERY`). The search text is split into the
  whole text plus each line with at least 3 content words (an incident's title,
  description, error templates), all fused in the same call. It's deterministic: no LLM,
  nothing new leaves the machine. Rewriting queries with an LLM was not built: it would
  cost a model call per search and the measured multi-query didn't help.
- **Re-ranker, opt-in** (`RERANKER=fastembed`): FastEmbed `TextCrossEncoder` with
  `Xenova/ms-marco-MiniLM-L-6-v2` (80 MB, Apache-2.0, CPU). It re-orders the first
  `RETRIEVAL_CANDIDATES` hits and gets only redacted text. If it fails, the fused order is
  kept and the search still answers.
- **Category filters**: `categories` on `/api/knowledge/search` and `/ask`, as a Qdrant
  payload filter (keyword index on `category`).
- **Metrics**: hit rate@3/5 and nDCG@5 added to the evaluation (binary relevance, each
  expected target counted once). New flags `--retrieval-mode`, `--multi-query` and
  `--reranker` run the ablation.

## Ablation (24 scenarios; 4 count for documents and sections, 3 for incidents)

Mock embedder (the default, and the baseline's):

| Metric | v1 baseline | dense | **hybrid** (default) | hybrid + multi-query | hybrid + re-ranker |
|---|---|---|---|---|---|
| Documents recall@3 / hit@3 | 1.00 | 1.00 / 1.00 | **1.00 / 1.00** | 0.75 / 0.75 | 0.75 / 0.75 |
| Documents MRR / nDCG@5 | 1.00 / – | 1.00 / 1.00 | **1.00 / 1.00** | 0.81 / 0.86 | 0.81 / 0.86 |
| Sections recall@5 | 0.75 | 0.75 | **0.83** | 0.92 | 0.75 |
| Sections MRR / nDCG@5 | 0.875 / – | 0.875 / 0.70 | **0.875 / 0.77** | 0.80 / 0.76 | 0.79 / 0.73 |
| Irrelevant passages in the pack (docs / sections) | 0.21 / 0.29 | 0.21 / 0.29 | **0.17 / 0.25** | 0.13 / 0.17 | 0.08 / 0.08 |
| Similar incidents MRR / nDCG@5 | 1.00 / – | 1.00 / 1.00 | **1.00 / 1.00** | 1.00 / 1.00 | 1.00 / 1.00 |
| Citation validity | 1.00 | 1.00 | **1.00** | 1.00 | 1.00 |

FastEmbed `BAAI/bge-small-en-v1.5` (`--configured-embedder`):

| Metric | dense | hybrid | hybrid + re-ranker |
|---|---|---|---|
| Documents recall@3 / MRR / nDCG@5 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | 0.75 / 0.81 / 0.86 |
| Sections recall@5 / MRR / nDCG@5 | 1.00 / 1.00 / 0.96 | 0.92 / 1.00 / 0.93 | 0.75 / 0.79 / 0.73 |
| Similar incidents MRR / nDCG@5 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 |

What it tells us:

- **Hybrid** keeps every document and incident score and improves sections and noise on
  the default setup. So it is the default, and it meets "equal or better than the
  baseline". With a real embedder, dense alone is already near perfect on this small
  corpus, and hybrid costs a little on sections. The sample documents have few exact
  identifiers for BM25 to win on. Real runbooks full of error codes are where it helps.
- **Multi-query** finds more of the expected sections at depth 5 and lets in less noise,
  but it ranks the right document lower (recall@3 1.00 → 0.75), so it stays opt-in.
- **The re-ranker** puts the least noise in the pack but ranks worse. `ms-marco` models
  were trained on short web questions; our queries are multi-line incident summaries.
  The evaluation corpus has 18 chunks, fewer than the 20 candidates, so the re-ranker
  alone decides the order, which is why both tables show the same numbers. It stays
  opt-in for larger collections and question-style searches.
- Only 4 scenarios count for documents, so one scenario moves a metric by 0.25. The
  IIAPP-9 golden dataset should grow this before any default is changed again.

## Alternatives considered

- **Weighted score fusion** (for example 0.7 × cosine + 0.3 × BM25): the BM25 scale
  depends on the corpus and the query length, so the weights would need tuning. RRF needs
  none and is built into Qdrant.
- **A bigger re-ranker** (`BAAI/bge-reranker-base`, 1 GB): too heavy for the RAM budget
  as a default; possible later via `RERANKER_MODEL`.
- **LLM query rewriting / HyDE:** a model call per search (cost, latency, one more place
  where text leaves the machine), for a gain not shown here.

## Consequences

- One Qdrant call per search (two prefetches inside). Latency is unchanged in practice.
- New settings: `RETRIEVAL_MODE`, `RETRIEVAL_MULTI_QUERY`, `RETRIEVAL_MAX_QUERIES`,
  `RETRIEVAL_CANDIDATES`, `RERANKER`, `RERANKER_MODEL`.
- The search response now says how it searched (`retrieval`, `queries`) and gives
  `rerank_score`.
