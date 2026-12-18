"""Knowledge base search and questions with citations (OPS-40, ADR 0011).

**search(query)**

1. Redact the query (it may contain an email or a token, like any text).
2. Find the **active** embedding configuration. Searches never mix
   configurations: during a rebuild (OPS-43) the old, active index answers.
3. Embed the query with the active configuration's embedder (rebuilt from its
   `embedding_configs` row), recorded in `llm_calls`.
4. Ask pgvector for the `top_k` nearest chunks of that configuration only.
5. Mark each chunk **relevant** or not: its score must reach RAG_MIN_SCORE,
   and it must contain RAG_MIN_KEYWORD_COVERAGE of the question's content words.

**ask(question)**

1. Search as above. No relevant chunk: answer "insufficient evidence in the
   knowledge base" **without** calling the LLM, rather than let it guess.
2. Otherwise send only the relevant chunks (redacted, fenced as untrusted
   data) to the LLM with the versioned prompt (kb_answer_v1), and parse its
   JSON answer (one repair attempt, like investigations).
3. Check the citations like P3 does: only IDs of chunks the model was shown
   count. An answer with no valid citation is kept but downgraded to
   "unsupported", with a warning, never presented as backed by the documents.
4. Record the question (redacted) and the outcome in the audit log.

If the active configuration's embedder can't be reached while the settings
point to a new configuration (a rebuild is pending), both answer "the
knowledge base is being re-indexed" instead of comparing vectors from
different configurations.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy.orm import Session

from app.ai.citations import InvalidCitation, split_citations
from app.ai.embeddings import EmbeddingProvider
from app.ai.embeddings.keywords import content_words, keyword_coverage
from app.ai.kb_answer import SCHEMA_NAME, InvalidKbAnswer, KbAnswer, parse_kb_answer
from app.ai.prompts import CURRENT_KB_PROMPT
from app.ai.prompts.kb_answer_v1 import Source
from app.ai.providers import LLMError, LLMProvider, StructuredRequest
from app.core.config import Settings, get_settings
from app.core.errors import RequestRejected
from app.evidence.ids import document_chunk_evidence_id
from app.models.document import Document
from app.models.knowledge import EmbeddingConfig, KnowledgeChunk
from app.preprocessing.redaction import Redactor
from app.repositories.document_repository import DocumentRepository
from app.repositories.knowledge_repository import KnowledgeRepository
from app.services.audit_service import AuditService
from app.services.knowledge_index_service import IndexUnavailable, KnowledgeIndexService
from app.services.llm_service import CallContext, LlmService

QUERY_PURPOSE = "knowledge_query"  # embedding the question (llm_calls.purpose)
ANSWER_PURPOSE = "knowledge_answer"
REPAIR_PURPOSE = "knowledge_answer_repair"
AUDIT_ENTITY = "knowledge_question"

INSUFFICIENT_EVIDENCE = (
    "Insufficient evidence in the knowledge base: no document passage is relevant enough "
    "to answer this question, so OpsPilot won't guess. Try other words, or upload the SOP, "
    "runbook or RCA report that covers it."
)
EMPTY_KNOWLEDGE_BASE = (
    "Insufficient evidence in the knowledge base: it has no searchable documents yet. "
    "Upload SOPs, runbooks or RCA reports first."
)
REINDEXING = (
    "The knowledge base is being re-indexed with new embedding settings, and the previous "
    "index can't be searched meanwhile. Try again when the re-embedding job has finished."
)
REBUILD_NOTE = "A re-index is pending; these results come from the previous (still active) index."
UNSUPPORTED = (
    "Warning: this answer cites none of the passages it was given, so the knowledge base "
    "doesn't back it. Don't rely on it; check the sources below yourself."
)
NOT_SHOWN = "not one of the passages the model was shown"


class SearchStatus(StrEnum):
    OK = "ok"  # at least one relevant chunk
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"  # nothing relevant (or no documents)
    REINDEXING = "reindexing"  # the active index can't be searched right now


class AnswerStatus(StrEnum):
    ANSWERED = "answered"  # with at least one valid citation
    UNSUPPORTED = "unsupported"  # the model cited none of its passages: a warning
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    REINDEXING = "reindexing"


@dataclass(frozen=True)
class SearchHit:
    chunk: KnowledgeChunk
    document: Document
    score: float  # cosine similarity, 1 = same direction
    keyword_coverage: float  # share of the question's content words in the chunk
    relevant: bool

    @property
    def evidence_id(self) -> str:
        return document_chunk_evidence_id(self.chunk.source_id, self.chunk.chunk_index)

    @property
    def where(self) -> str:
        """Where in the document: "page 2", or the heading path without the title."""
        if self.chunk.page:
            return f"page {self.chunk.page}"
        section = self.chunk.section or ""
        title = self.document.title
        if section == title:
            return ""
        return section.removeprefix(f"{title} > ")

    def source(self) -> Source:
        return Source(self.evidence_id, self.document.title, self.where, self.chunk.text)


@dataclass
class SearchOutcome:
    query: str  # redacted: what was embedded
    redactions: dict[str, int]
    status: SearchStatus
    message: str | None
    config: EmbeddingConfig | None
    top_k: int
    min_score: float
    min_keyword_coverage: float
    hits: list[SearchHit] = field(default_factory=list)

    @property
    def relevant(self) -> list[SearchHit]:
        return [hit for hit in self.hits if hit.relevant]


@dataclass
class AnswerOutcome:
    search: SearchOutcome
    status: AnswerStatus
    answer: str
    message: str | None = None
    citations: list[SearchHit] = field(default_factory=list)
    invalid_citations: list[InvalidCitation] = field(default_factory=list)
    sources: list[SearchHit] = field(default_factory=list)  # what the model was shown
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    repaired: bool = False

    @property
    def citation_score(self) -> float | None:
        total = len(self.citations) + len(self.invalid_citations)
        return round(len(self.citations) / total, 4) if total else None


class KnowledgeSearchService:
    def __init__(
        self,
        session: Session,
        llm_provider: Callable[[], LLMProvider],
        settings: Settings | None = None,
        audit: AuditService | None = None,
        embedder_for: Callable[[EmbeddingConfig], EmbeddingProvider] | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.llm_provider = llm_provider  # called only when an answer is needed
        self.audit = audit or AuditService(session)
        self.knowledge = KnowledgeRepository(session)
        self.documents = DocumentRepository(session)
        self.index = KnowledgeIndexService(session, self.settings, self.audit)
        self.embedder_for = embedder_for or self.index.provider_for

    # --- Search ----------------------------------------------------------------------

    def search(self, query: str, top_k: int | None = None) -> SearchOutcome:
        redacted = Redactor.from_settings(self.settings).redact(query)
        outcome = SearchOutcome(
            query=redacted.text,
            redactions=dict(redacted.counts),
            status=SearchStatus.INSUFFICIENT_EVIDENCE,
            message=EMPTY_KNOWLEDGE_BASE,
            config=None,
            top_k=top_k or self.settings.rag_top_k,
            min_score=self.settings.rag_min_score,
            min_keyword_coverage=self.settings.rag_min_keyword_coverage,
        )
        config = self.knowledge.active_config()
        if config is None:  # nothing was ever indexed
            return outcome
        outcome.config = config
        rebuilding = config.fingerprint != self.settings.embedding_fingerprint

        try:
            vector = self.index.embed_for_search(
                config, outcome.query, CallContext(QUERY_PURPOSE), embedder_for=self.embedder_for
            )
        except IndexUnavailable:  # the old embedder is gone; never mix configurations
            outcome.status, outcome.message = SearchStatus.REINDEXING, REINDEXING
            return outcome

        found = self.knowledge.search(config, vector, outcome.top_k)
        documents = self.documents.get_many(sorted({chunk.source_id for chunk, _ in found}))
        words = content_words(outcome.query)
        for chunk, score in found:
            document = documents.get(chunk.source_id)
            if document is None:  # deleted meanwhile
                continue
            coverage = keyword_coverage(words, [document.title, chunk.section or "", chunk.text])
            relevant = score >= outcome.min_score and coverage >= outcome.min_keyword_coverage
            outcome.hits.append(
                SearchHit(chunk, document, round(score, 4), round(coverage, 4), relevant)
            )

        if outcome.relevant:
            outcome.status = SearchStatus.OK
            outcome.message = REBUILD_NOTE if rebuilding else None
        else:
            outcome.message = INSUFFICIENT_EVIDENCE if outcome.hits else EMPTY_KNOWLEDGE_BASE
        return outcome

    # --- Questions -------------------------------------------------------------------

    def ask(self, question: str, top_k: int | None = None) -> AnswerOutcome:
        search = self.search(question, top_k)
        if search.status != SearchStatus.OK:
            outcome = AnswerOutcome(
                search=search,
                status=AnswerStatus(search.status.value),
                answer=search.message or INSUFFICIENT_EVIDENCE,
            )
        else:
            outcome = self._answer(search)
        self._audit(outcome)
        self.session.commit()
        return outcome

    def _answer(self, search: SearchOutcome) -> AnswerOutcome:
        prompt = CURRENT_KB_PROMPT
        sources = search.relevant
        shown = [hit.source() for hit in sources]
        provider = self.llm_provider()
        llm = LlmService(self.session, provider)
        outcome = AnswerOutcome(
            search=search,
            status=AnswerStatus.ANSWERED,
            answer="",
            sources=sources,
            provider=provider.name,
            prompt_version=prompt.VERSION,
        )

        def call(messages, purpose: str) -> str:
            try:
                response = llm.generate_structured(
                    StructuredRequest(messages, KbAnswer.model_json_schema(), SCHEMA_NAME),
                    CallContext(purpose, prompt_version=prompt.VERSION),
                )
            except LLMError as error:
                raise RequestRejected(
                    503, f"The language model could not answer ({error.kind}): {error}"
                ) from error
            outcome.model = response.model
            return response.text

        text = call(prompt.build_messages(search.query, shown), ANSWER_PURPOSE)
        try:
            answer = parse_kb_answer(text)
        except InvalidKbAnswer as first:
            messages = prompt.build_repair_messages(search.query, shown, text, first.problems)
            try:
                answer = parse_kb_answer(call(messages, REPAIR_PURPOSE))
            except InvalidKbAnswer as second:
                raise RequestRejected(
                    502,
                    "The language model's answer was still invalid after one repair attempt: "
                    + "; ".join(second.problems),
                ) from second
            outcome.repaired = True

        outcome.answer = answer.answer
        if answer.insufficient_evidence:
            # The model read the passages and found no answer: say so, cite nothing.
            outcome.status = AnswerStatus.INSUFFICIENT_EVIDENCE
            outcome.message = INSUFFICIENT_EVIDENCE
            return outcome

        by_id = {hit.evidence_id: hit for hit in sources}
        valid, invalid = split_citations(answer.cited_ids(), by_id, lambda _: NOT_SHOWN)
        outcome.citations = [by_id[evidence_id] for evidence_id in valid]
        outcome.invalid_citations = invalid
        if not valid:
            outcome.status, outcome.message = AnswerStatus.UNSUPPORTED, UNSUPPORTED
        elif invalid:
            outcome.message = (
                f"{len(invalid)} citation(s) were not among the passages the model was shown "
                "and were ignored."
            )
        return outcome

    def _audit(self, outcome: AnswerOutcome) -> None:
        """One event per question: the redacted question and what came back."""
        question = outcome.search.query
        self.audit.record(
            action="knowledge.asked",
            entity_type=AUDIT_ENTITY,
            # The same question always gets the same ID, so repeats are easy to find.
            entity_id=hashlib.sha256(question.encode("utf-8")).hexdigest()[:12],
            after={
                "question": question,
                "status": outcome.status,
                "embedding_config_id": outcome.search.config.id if outcome.search.config else None,
                "sources": [hit.evidence_id for hit in outcome.sources],
                "citations": [hit.evidence_id for hit in outcome.citations],
                "invalid_citations": [c.evidence_id for c in outcome.invalid_citations],
                "provider": outcome.provider,
                "model": outcome.model,
                "prompt_version": outcome.prompt_version,
                "repaired": outcome.repaired,
            },
        )
