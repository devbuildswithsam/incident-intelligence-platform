"""Vectors in Qdrant: one collection per embedding configuration (IIAPP-3, ADR 0020).

Postgres stays the source of truth: `knowledge_chunks` holds every chunk's
redacted text and metadata. Qdrant holds only what search needs, per chunk:

- a **point** whose ID is the chunk's `knowledge_chunks.id`;
- two named vectors: `dense` (the embedding model's, cosine) and `sparse`
  (BM25 word weights, app/ai/embeddings/sparse.py; Qdrant adds the IDF part);
- a small **payload** for filters: source type and ID, chunk number, and the
  source's metadata (document category and type, incident service and dates).

Each embedding configuration gets its own collection, `<prefix>_cfg<id>_<fingerprint>`,
so vectors of different models are never compared, and a rebuild (OPS-43)
fills a new collection while the old one keeps answering.

**Keeping the two in sync.** Vectors are written before the chunk is marked
embedded, and searches look the chunks up in Postgres, dropping any ID that
isn't there: a point left behind by a failed transaction is never shown.
`python -m app.scripts.reindex` finds and repairs any difference.

No business rules, no commits. Qdrant calls are synchronous and quick; a
Qdrant that can't be reached raises VectorStoreUnavailable: an API request
answers 503, a job step fails with the reason and can be retried.
"""

import math
import os
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client import models as qm
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from app.ai.embeddings.sparse import SparseVector
from app.core.config import Settings, get_settings
from app.core.errors import RequestRejected
from app.models.knowledge import EmbeddingConfig, KnowledgeSourceType

DENSE = "dense"
SPARSE = "sparse"
PREFIX_VARIABLE = "QDRANT_COLLECTION_PREFIX"
IN_MEMORY = ":memory:"  # QDRANT_URL for tests: a Qdrant inside the process
SCROLL_PAGE = 1000


class VectorStoreUnavailable(RequestRejected):
    """Qdrant could not be reached or refused the call (HTTP 503)."""

    def __init__(self, message: str) -> None:
        super().__init__(503, message)


@dataclass(frozen=True)
class SearchQuery:
    """One search text as vectors: by meaning (dense) and by words (sparse)."""

    dense: list[float]
    sparse: SparseVector

    @classmethod
    def dense_only(cls, vector: list[float]) -> "SearchQuery":
        return cls(vector, SparseVector(indices=[], values=[]))


@dataclass(frozen=True)
class VectorPoint:
    """What is stored in Qdrant for one chunk."""

    chunk_id: int
    dense: list[float]
    sparse: SparseVector
    payload: dict[str, Any]


@lru_cache(maxsize=4)
def _client(url: str, api_key: str | None, timeout: float) -> QdrantClient:
    if url == IN_MEMORY:
        return QdrantClient(location=IN_MEMORY)
    return QdrantClient(url=url, api_key=api_key, timeout=int(timeout))


def qdrant_client(settings: Settings | None = None) -> QdrantClient:
    """The Qdrant client for QDRANT_URL (one per process)."""
    settings = settings or get_settings()
    key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return _client(settings.qdrant_url, key, settings.qdrant_timeout_seconds)


@contextmanager
def scratch_collections(label: str) -> Iterator[None]:
    """Use throw-away collections for a while, then drop them (the evaluation run).

    A database transaction can be rolled back; Qdrant writes can't. Code that
    rolls back its data at the end (the evaluation, OPS-90) works in collections
    named `<prefix>_<label>_...` instead, so the real ones never get points
    whose chunks were rolled back. Set as QDRANT_COLLECTION_PREFIX, so settings
    rebuilt inside the block (the evaluation overrides some) keep it."""
    original = get_settings().qdrant_collection_prefix
    scratch = f"{original}_{label}"
    before = os.environ.get(PREFIX_VARIABLE)
    os.environ[PREFIX_VARIABLE] = scratch
    get_settings.cache_clear()
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(PREFIX_VARIABLE, None)
        else:
            os.environ[PREFIX_VARIABLE] = before
        get_settings.cache_clear()
        client = qdrant_client()
        for collection in client.get_collections().collections:
            if collection.name.startswith(f"{scratch}_"):
                client.delete_collection(collection.name)


# Collections this process has seen or created, so a write needn't ask Qdrant
# first. If one disappears anyway (a wiped volume), the 404 is caught and it
# is created again (see `upsert`).
_known_collections: set[str] = set()


def reset_client_cache() -> None:
    """Forget the clients (tests: a fresh in-memory Qdrant per test)."""
    _client.cache_clear()
    _known_collections.clear()


class VectorRepository:
    def __init__(self, client: QdrantClient | None = None, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.client = client or qdrant_client(self.settings)

    def collection_name(self, config: EmbeddingConfig) -> str:
        return f"{self.settings.qdrant_collection_prefix}_cfg{config.id}_{config.fingerprint}"

    # --- Collections -------------------------------------------------------------------

    def collection_exists(self, config: EmbeddingConfig) -> bool:
        return bool(self._call(self.client.collection_exists, self.collection_name(config)))

    def ensure_collection(self, config: EmbeddingConfig, *, fresh: bool = False) -> str:
        """Create the configuration's collection if missing. `fresh`: drop any old one
        first (a configuration registered just now can't have vectors yet, so
        anything found is left over from an earlier database)."""
        name = self.collection_name(config)
        if fresh:
            self.drop_collection(config)
        elif name in _known_collections or self.collection_exists(config):
            _known_collections.add(name)
            return name
        self._call(
            self.client.create_collection,
            name,
            vectors_config={
                DENSE: qm.VectorParams(size=config.dimension, distance=qm.Distance.COSINE)
            },
            sparse_vectors_config={SPARSE: qm.SparseVectorParams(modifier=qm.Modifier.IDF)},
        )
        for field, schema in (
            ("source_type", qm.PayloadSchemaType.KEYWORD),
            ("source_id", qm.PayloadSchemaType.INTEGER),
            ("category", qm.PayloadSchemaType.KEYWORD),  # filters (IIAPP-4)
        ):
            if self.settings.qdrant_url != IN_MEMORY:  # the in-process Qdrant has no indexes
                self._call(self.client.create_payload_index, name, field, schema)
        _known_collections.add(name)
        return name

    def drop_collection(self, config: EmbeddingConfig) -> bool:
        """Delete the configuration's collection. True if there was one."""
        name = self.collection_name(config)
        _known_collections.discard(name)
        if not self._call(self.client.collection_exists, name):
            return False
        self._call(self.client.delete_collection, name)
        return True

    # --- Points --------------------------------------------------------------------------

    def upsert(self, config: EmbeddingConfig, points: Sequence[VectorPoint]) -> None:
        """Write the points, creating the collection if missing (a new or wiped Qdrant)."""
        if not points:
            return
        self.ensure_collection(config)
        if self._on_collection(self._upsert, config, points, missing=MISSING) is MISSING:
            _known_collections.discard(self.collection_name(config))  # removed meanwhile
            self.ensure_collection(config)
            self._call(self._upsert, config, points)

    def _upsert(self, config: EmbeddingConfig, points: Sequence[VectorPoint]) -> None:
        self.client.upsert(
            self.collection_name(config),
            points=[
                qm.PointStruct(
                    id=point.chunk_id,
                    vector={
                        DENSE: point.dense,
                        SPARSE: qm.SparseVector(
                            indices=point.sparse.indices, values=point.sparse.values
                        ),
                    },
                    payload=point.payload,
                )
                for point in points
            ],
            wait=True,
        )

    def delete_source(
        self, config: EmbeddingConfig, source_type: KnowledgeSourceType, source_id: int
    ) -> None:
        """Delete every point of one document or incident in this configuration."""
        self._on_collection(
            self.client.delete,
            self.collection_name(config),
            points_selector=qm.FilterSelector(
                filter=qm.Filter(
                    must=[
                        _match("source_type", KnowledgeSourceType(source_type).value),
                        _match("source_id", source_id),
                    ]
                )
            ),
            wait=True,
        )

    def delete_points(self, config: EmbeddingConfig, chunk_ids: Iterable[int]) -> None:
        ids = list(chunk_ids)
        if ids:
            self._on_collection(
                self.client.delete,
                self.collection_name(config),
                points_selector=qm.PointIdsList(points=ids),
                wait=True,
            )

    def point_ids(self, config: EmbeddingConfig) -> set[int]:
        """Every point ID in the configuration's collection (for reindex checks)."""
        ids: set[int] = set()
        offset = None
        while True:
            page = self._on_collection(
                self.client.scroll,
                self.collection_name(config),
                limit=SCROLL_PAGE,
                offset=offset,
                with_payload=False,
                with_vectors=False,
                missing=([], None),
            )
            points, offset = page
            ids.update(int(point.id) for point in points)
            if offset is None:
                return ids

    def dense_vector(self, config: EmbeddingConfig, chunk_id: int) -> list[float] | None:
        """A stored chunk's dense vector, or None if it has none."""
        found = self._on_collection(
            self.client.retrieve,
            self.collection_name(config),
            [chunk_id],
            with_vectors=[DENSE],
            missing=[],
        )
        if not found or not isinstance(found[0].vector, dict):
            return None
        vector = found[0].vector.get(DENSE)
        return [float(value) for value in vector] if isinstance(vector, list) else None

    # --- Search --------------------------------------------------------------------------

    def search(
        self,
        config: EmbeddingConfig,
        queries: Sequence[SearchQuery],
        limit: int,
        source_types: Sequence[KnowledgeSourceType],
        *,
        hybrid: bool = True,
        candidates: int = 20,
        categories: Sequence[str] | None = None,
    ) -> list[tuple[int, float]]:
        """The `limit` best chunks for one or more queries (IIAPP-4), best first, as
        (chunk id, cosine similarity to the **first** query's dense vector).

        - One query, dense only: the nearest vectors (as in IIAPP-3).
        - Otherwise every query asks twice, by meaning (dense) and by words
          (sparse, if `hybrid`), `candidates` each; Qdrant merges the lists with
          **Reciprocal Rank Fusion** (RRF): a chunk ranked high in several lists
          wins. RRF only looks at ranks, so lists with different score scales
          (cosine, BM25) can be merged fairly.

        The order is the fused one, but the score returned is always the cosine
        similarity (from the dense vectors Qdrant sends back), so score floors
        such as RAG_MIN_SCORE keep their meaning.
        """
        if not queries:
            return []
        must = [
            qm.FieldCondition(
                key="source_type",
                match=qm.MatchAny(any=[KnowledgeSourceType(t).value for t in source_types]),
            )
        ]
        if categories:
            must.append(qm.FieldCondition(key="category", match=qm.MatchAny(any=list(categories))))
        where = qm.Filter(must=must)
        prefetch = []
        for query in queries:
            prefetch.append(qm.Prefetch(query=query.dense, using=DENSE, limit=candidates))
            if hybrid and query.sparse.indices:
                sparse = qm.SparseVector(indices=query.sparse.indices, values=query.sparse.values)
                prefetch.append(qm.Prefetch(query=sparse, using=SPARSE, limit=candidates))
        if len(prefetch) == 1:
            arguments: dict[str, Any] = {"query": queries[0].dense, "using": DENSE}
        else:
            arguments = {"prefetch": prefetch, "query": qm.FusionQuery(fusion=qm.Fusion.RRF)}
            for item in prefetch:
                item.filter = where
        result = self._on_collection(
            self.client.query_points,
            self.collection_name(config),
            query_filter=where,
            limit=limit,
            with_payload=False,
            with_vectors=[DENSE],
            missing=None,
            **arguments,
        )
        if not result:
            return []
        reference = queries[0].dense
        return [(int(point.id), _cosine(reference, point.vector)) for point in result.points]

    def _call(self, method: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return method(*args, **kwargs)
        except (ResponseHandlingException, UnexpectedResponse, ConnectionError) as error:
            raise VectorStoreUnavailable(f"Qdrant: {type(error).__name__}: {error}") from error

    def _on_collection(self, method: Any, *args: Any, missing: Any = None, **kwargs: Any) -> Any:
        """Call a method on one collection; `missing` if the collection doesn't exist
        (one round trip instead of asking first)."""
        try:
            return self._call(method, *args, **kwargs)
        except VectorStoreUnavailable as error:
            if _collection_missing(error.__cause__):
                return missing
            raise
        except ValueError as error:  # the in-process Qdrant (tests)
            if _collection_missing(error):
                return missing
            raise


MISSING = object()


def _cosine(reference: list[float], vector: Any) -> float:
    """Cosine similarity of two vectors (Qdrant returns its cosine vectors at length 1)."""
    dense = vector.get(DENSE) if isinstance(vector, dict) else None
    if not dense:
        return 0.0
    dot = sum(a * b for a, b in zip(reference, dense, strict=False))
    norm = math.sqrt(sum(a * a for a in reference)) * math.sqrt(sum(b * b for b in dense))
    return dot / norm if norm else 0.0


def _collection_missing(error: BaseException | None) -> bool:
    if isinstance(error, UnexpectedResponse):
        return error.status_code == 404
    return isinstance(error, ValueError) and "not found" in str(error).lower()


def _match(key: str, value: str | int) -> qm.FieldCondition:
    return qm.FieldCondition(key=key, match=qm.MatchValue(value=value))
