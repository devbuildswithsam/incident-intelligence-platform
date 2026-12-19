"""API shapes for knowledge base search and questions (OPS-40) and re-embedding (OPS-43)."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.ai.citations import InvalidCitation
from app.models.document import DocumentCategory
from app.models.knowledge import EmbeddingConfig
from app.schemas.document import EmbeddingConfigRead
from app.schemas.guardrails import GuardrailEntry
from app.schemas.job import JobRead
from app.services.knowledge_search_service import (
    AnswerOutcome,
    AnswerStatus,
    SearchHit,
    SearchOutcome,
    SearchStatus,
)
from app.services.reembed_service import IndexStatus

QueryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
TopK = Annotated[int | None, Field(default=None, ge=1, le=50)]


# Only documents of these categories (IIAPP-4, a Qdrant payload filter). Empty: all.
Categories = Annotated[list[DocumentCategory], Field(default_factory=list, max_length=10)]


class SearchRequest(BaseModel):
    query: QueryText
    # How many chunks to return. Default: RAG_TOP_K.
    top_k: TopK = None
    categories: Categories


class AskRequest(BaseModel):
    question: QueryText
    # How many chunks to retrieve before the relevance check. Default: RAG_TOP_K.
    top_k: TopK = None
    categories: Categories


class SearchHitRead(BaseModel):
    """One chunk found by a search, with where it comes from (for the citation)."""

    evidence_id: str  # EV-DOC-<document>#c<chunk>: cite this
    chunk_id: int
    document_id: int
    document_title: str
    document_category: DocumentCategory
    chunk_index: int
    section: str | None  # heading path (Markdown)
    page: int | None  # page number (PDF)
    text: str  # redacted
    score: float  # cosine similarity, 1 = same direction
    keyword_coverage: float  # share of the question's content words found in it
    relevant: bool  # passed RAG_MIN_SCORE and RAG_MIN_KEYWORD_COVERAGE
    rerank_score: float | None = None  # the re-ranker's score, when RERANKER is on

    @classmethod
    def from_hit(cls, hit: SearchHit) -> "SearchHitRead":
        return cls(
            evidence_id=hit.evidence_id,
            chunk_id=hit.chunk.id,
            document_id=hit.document.id,
            document_title=hit.document.title,
            document_category=hit.document.category,
            chunk_index=hit.chunk.chunk_index,
            section=hit.chunk.section,
            page=hit.chunk.page,
            text=hit.chunk.text,
            score=hit.score,
            keyword_coverage=hit.keyword_coverage,
            relevant=hit.relevant,
            rerank_score=hit.rerank_score,
        )


class SearchResponse(BaseModel):
    query: str  # after redaction: what was searched for
    redactions: dict[str, int]  # e.g. {"email": 1}
    status: SearchStatus
    message: str | None
    # The active configuration searched; None while the knowledge base is empty.
    embedding_config: EmbeddingConfigRead | None
    top_k: int
    min_score: float
    min_keyword_coverage: float
    results: list[SearchHitRead]  # best first, relevant or not
    retrieval: str  # how: "hybrid", "dense", plus "N queries" and "re-ranked"
    queries: list[str]  # the redacted sub-queries searched (multi-query)

    @classmethod
    def from_outcome(cls, outcome: SearchOutcome) -> "SearchResponse":
        config = outcome.config
        return cls(
            query=outcome.query,
            redactions=outcome.redactions,
            status=outcome.status,
            message=outcome.message,
            embedding_config=EmbeddingConfigRead.model_validate(config) if config else None,
            top_k=outcome.top_k,
            min_score=outcome.min_score,
            min_keyword_coverage=outcome.min_keyword_coverage,
            results=[SearchHitRead.from_hit(hit) for hit in outcome.hits],
            retrieval=outcome.retrieval,
            queries=outcome.queries,
        )


class AskResponse(BaseModel):
    question: str  # after redaction: what the model saw
    status: AnswerStatus
    answer: str
    message: str | None  # a warning or note about the answer
    citations: list[SearchHitRead]  # valid citations: passages the model was shown
    invalid_citations: list[InvalidCitation]  # cited, but not shown to the model
    citation_score: float | None  # valid / all citations; None if nothing was cited
    sources: list[SearchHitRead]  # every passage the model was shown
    search: SearchResponse  # the retrieval behind the answer, scores included
    provider: str | None  # None when no LLM was called (e.g. insufficient evidence)
    model: str | None
    prompt_version: str | None
    repaired: bool  # the first answer was invalid and one repair call fixed it
    # IIAPP-8: what the guardrails removed (instructions in passages, unredacted data).
    guardrails: list[GuardrailEntry] = []

    @classmethod
    def from_outcome(cls, outcome: AnswerOutcome) -> "AskResponse":
        return cls(
            question=outcome.search.query,
            status=outcome.status,
            answer=outcome.answer,
            message=outcome.message,
            citations=[SearchHitRead.from_hit(hit) for hit in outcome.citations],
            invalid_citations=outcome.invalid_citations,
            citation_score=outcome.citation_score,
            sources=[SearchHitRead.from_hit(hit) for hit in outcome.sources],
            search=SearchResponse.from_outcome(outcome.search),
            provider=outcome.provider,
            model=outcome.model,
            prompt_version=outcome.prompt_version,
            repaired=outcome.repaired,
            guardrails=[GuardrailEntry(**entry) for entry in outcome.guardrails],
        )


# --- Re-embedding (OPS-43) ---------------------------------------------------------------------


class IndexConfigRead(EmbeddingConfigRead):
    """One embedding configuration and how many chunks it holds."""

    retired_at: datetime | None
    chunks: int
    embedded_chunks: int


class IndexStatusResponse(BaseModel):
    """Does the knowledge index use the configured embedding settings?"""

    settings_fingerprint: str
    rebuild_needed: bool  # the settings point to another configuration than the active one
    message: str
    active: IndexConfigRead | None  # the one searches use
    target: IndexConfigRead | None  # the settings' configuration, when it isn't active yet
    configs: list[IndexConfigRead]  # every configuration ever used
    job: JobRead | None  # the latest re-embedding job, with its steps' progress

    @classmethod
    def from_status(cls, status: IndexStatus) -> "IndexStatusResponse":
        def read(config: EmbeddingConfig | None) -> IndexConfigRead | None:
            if config is None:
                return None
            chunks, embedded = status.chunk_counts.get(config.id, (0, 0))
            base = EmbeddingConfigRead.model_validate(config).model_dump()
            return IndexConfigRead(
                **base, retired_at=config.retired_at, chunks=chunks, embedded_chunks=embedded
            )

        return cls(
            settings_fingerprint=status.settings_fingerprint,
            rebuild_needed=status.rebuild_needed,
            message=status.message,
            active=read(status.active),
            target=read(status.target),
            configs=[c for c in (read(config) for config in status.configs) if c is not None],
            job=JobRead.model_validate(status.job) if status.job is not None else None,
        )
