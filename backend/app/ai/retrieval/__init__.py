"""Retrieval helpers that need no database or web framework (IIAPP-4, ADR 0024).

- `sub_queries`: one search text split into a few focused queries (multi-query).
- `Reranker`: re-orders candidate passages with a local cross-encoder model.
"""

from app.ai.retrieval.multi_query import sub_queries
from app.ai.retrieval.reranker import FastEmbedReranker, Reranker, build_reranker

__all__ = ["FastEmbedReranker", "Reranker", "build_reranker", "sub_queries"]
