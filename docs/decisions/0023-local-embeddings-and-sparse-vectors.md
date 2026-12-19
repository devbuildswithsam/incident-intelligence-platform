# 0023. Local dense embeddings with FastEmbed; sparse BM25 vectors built in

- **Status:** Accepted
- **Date:** 2026-12-19
- **Jira:** IIAPP-3

## Context

IIAPP-3 stores two vectors per chunk in Qdrant (ADR 0020):

- a **dense** vector, from an embedding model, that captures meaning;
- a **sparse** vector, word weights, that captures exact words (error codes, service and
  setting names such as `max_pool_size`). Hybrid search (IIAPP-4) combines them.

The brief asks for free, local models where possible ("FastEmbed dense + sparse BM25"),
with Ollama and hosted OpenAI-compatible APIs staying optional, and everything must run
offline with mocks.

## Decision

**Dense: a new `fastembed` option for `EMBEDDING_PROVIDER`.**

- `mock` stays the default: offline, deterministic, what the tests and the evaluation
  baseline use.
- `fastembed` runs `BAAI/bge-small-en-v1.5` (384 dimensions, ~67 MB, MIT) with ONNX Runtime
  on the CPU. There is no key and no PyTorch. The model is downloaded from Hugging Face
  once, into `FASTEMBED_CACHE_DIR` (a Docker volume, `models`), and the text never leaves
  the machine.
- Questions use `query_embed` and passages use `embed`, as BGE expects.
- `openai_compatible` (Ollama, hosted APIs) stays, unchanged.
- `fastembed` is imported only when chosen, so the default setup doesn't load ONNX Runtime.

**Sparse: a small built-in BM25 encoder** (`app/ai/embeddings/sparse.py`).

- Words are lower-cased, identifiers are kept whole (`payment-gateway`, `v2.4`) and a few
  stop words are dropped. Each word is hashed to a stable 32-bit ID (blake2b).
- The BM25 term-frequency weight (k1 = 1.2, b = 0.75) is the value. A question gives each
  word weight 1.
- Qdrant adds the other half of BM25, inverse document frequency, from the whole
  collection (`Modifier.IDF`).
- Only redacted text is encoded, like the dense vectors.

## Alternatives considered

- **FastEmbed's `Qdrant/bm25` sparse model.** Same formula, but it downloads its files on
  first use and adds stemming. Our encoder is about 60 lines, needs no download, and gives
  identical vectors in tests, CI and production. The ID space is ours, so changing the
  encoder later means a re-index (`app.scripts.reindex --fresh`).
- **SPLADE or another learned sparse model.** Better recall on natural language, but a
  bigger model and slower on a CPU; not needed at our size.
- **Replace `openai_compatible` with FastEmbed.** The brief keeps Ollama and hosted APIs
  optional, and some teams already run Ollama. Both stay.
- **Make FastEmbed the default.** Real semantic quality out of the box, but a download on
  first start, and the mock baseline would no longer be comparable. Opt-in for now.

## Consequences

- One new dependency, `fastembed` (it pulls in `onnxruntime`, `tokenizers` and
  `huggingface-hub`). The backend image grows by roughly 100 MB. Nothing is loaded unless
  `EMBEDDING_PROVIDER=fastembed`.
- Switching to FastEmbed changes the embedding fingerprint: run
  `python -m app.scripts.reembed --start`. The old index answers until the new one is
  complete (OPS-43).
- The sparse vectors are written from IIAPP-3 on, so IIAPP-4 only has to query them.
