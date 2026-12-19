"""Knowledge base search and questions with citations (OPS-40, ADR 0011).

**search(query)**

1. Redact the query (it may contain an email or a token, like any text).
2. Find the **active** embedding configuration. Searches never mix
   configurations: during a rebuild (OPS-43) the old, active index answers.
3. Split it into a few focused queries (multi-query, IIAPP-4: the whole text
   and each informative line) and embed each with the active configuration's
   embedder (rebuilt from its `embedding_configs` row), recorded in `llm_calls`.
   Each also gets a sparse (BM25 word) vector.
4. Ask Qdrant (that configuration only) by meaning and by words for every
   query, fused with Reciprocal Rank Fusion (RETRIEVAL_MODE=hybrid; "dense"
   is meaning only). Optional category filter.
5. Optionally re-rank the candidates with a local cross-encoder (RERANKER),
   then keep `top_k`. If the re-ranker fails, the fused order is kept.
6. Mark each chunk **relevant** or not: its cosine similarity must reach
   RAG_MIN_SCORE, and it must contain RAG_MIN_KEYWORD_COVERAGE of the
   question's content words.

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
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

from sqlalchemy.orm import Session

from app.ai.citations import InvalidCitation, split_citations
from app.ai.embeddings import EmbeddingProvider
from app.ai.embeddings.keywords import content_words, keyword_coverage
from app.ai.embeddings.sparse import encode_query
from app.ai.errors import LLMError
from app.ai.kb_answer import InvalidKbAnswer, KbAnswer, parse_kb_answer
from app.ai.llm import ChatLlm, StructuredRequest
from app.ai.prompts import CURRENT_KB_PROMPT
from app.ai.prompts.kb_answer_v1 import Source
from app.ai.retrieval import Reranker, build_reranker, sub_queries
from app.core.config import Settings, get_settings
from app.core.errors import RequestRejected
from app.evidence.ids import document_chunk_evidence_id
from app.guardrails.service import GuardrailLog, limit_ai_use, refuse_injection
from app.models.document import Document
from app.models.knowledge import EmbeddingConfig, KnowledgeChunk
from app.preprocessing.redaction import Redactor
from app.repositories.document_repository import DocumentRepository
from app.repositories.knowledge_repository import KnowledgeRepository
from app.repositories.vector_repository import SearchQuery
from app.services.audit_service import AuditService
from app.services.knowledge_index_service import IndexUnavailable, KnowledgeIndexService
from app.services.llm_service import CallContext, LlmService

logger = logging.getLogger(__name__)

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
    rerank_score: float | None = None  # the cross-encoder's, when re-ranked (IIAPP-4)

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
    retrieval: str = "dense"  # how it was found, e.g. "hybrid, 3 queries, re-ranked"
    queries: list[str] = field(default_factory=list)  # the (redacted) sub-queries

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
    # IIAPP-8: what the guardrails removed from the passages or the answer.
    guardrails: list[dict[str, str]] = field(default_factory=list)

    @property
    def citation_score(self) -> float | None:
        total = len(self.citations) + len(self.invalid_citations)
        return round(len(self.citations) / total, 4) if total else None


def question_id(question: str) -> str:
    """The audit ID of a (redacted) question: the same question, the same ID."""
    return hashlib.sha256(question.encode("utf-8")).hexdigest()[:12]


class KnowledgeSearchService:
    def __init__(
        self,
        session: Session,
        make_llm: Callable[[], ChatLlm],
        settings: Settings | None = None,
        audit: AuditService | None = None,
        embedder_for: Callable[[EmbeddingConfig], EmbeddingProvider] | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.reranker = reranker or build_reranker(self.settings)
        self.make_llm = make_llm  # called only when an answer is needed
        self.audit = audit or AuditService(session)
        self.knowledge = KnowledgeRepository(session)
        self.documents = DocumentRepository(session)
        self.index = KnowledgeIndexService(session, self.settings, self.audit)
        self.embedder_for = embedder_for or self.index.provider_for

    # --- Search ----------------------------------------------------------------------

    def search(
        self, query: str, top_k: int | None = None, categories: Sequence[str] | None = None
    ) -> SearchOutcome:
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

        settings = self.settings
        outcome.queries = (
            sub_queries(outcome.query, settings.retrieval_max_queries)
            if settings.retrieval_multi_query
            else [outcome.query]
        )
        try:
            queries = [
                SearchQuery(
                    self.index.embed_for_search(
                        config, text, CallContext(QUERY_PURPOSE), embedder_for=self.embedder_for
                    ),
                    encode_query(text),
                )
                for text in outcome.queries
            ]
        except IndexUnavailable:  # the old embedder is gone; never mix configurations
            outcome.status, outcome.message = SearchStatus.REINDEXING, REINDEXING
            return outcome

        hybrid = settings.retrieval_mode == "hybrid"
        limit = (
            max(outcome.top_k, settings.retrieval_candidates) if self.reranker else outcome.top_k
        )
        found = self.knowledge.search(
            config,
            queries,
            limit,
            hybrid=hybrid,
            candidates=settings.retrieval_candidates,
            categories=categories,
        )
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
        reranked = self._rerank(outcome)
        outcome.hits = outcome.hits[: outcome.top_k]
        outcome.retrieval = ", ".join(
            part
            for part in (
                "hybrid" if hybrid else "dense",
                f"{len(queries)} queries" if len(queries) > 1 else "",
                "re-ranked" if reranked else "",
            )
            if part
        )

        if outcome.relevant:
            outcome.status = SearchStatus.OK
            outcome.message = REBUILD_NOTE if rebuilding else None
        else:
            outcome.message = INSUFFICIENT_EVIDENCE if outcome.hits else EMPTY_KNOWLEDGE_BASE
        return outcome

    def _rerank(self, outcome: SearchOutcome) -> bool:
        """Re-order the hits with the cross-encoder (best first). False if not used or it
        failed (then the fused order stays: a search never fails for the re-ranker)."""
        if self.reranker is None or len(outcome.hits) < 2:
            return False
        passages = [f"{hit.chunk.section or ''}\n{hit.chunk.text}".strip() for hit in outcome.hits]
        try:
            scores = self.reranker.scores(outcome.query, passages)
        except LLMError as error:
            logger.warning("Re-ranking skipped (%s): %s", self.reranker.name, error)
            return False
        rescored = [
            replace(hit, rerank_score=round(score, 4))
            for hit, score in zip(outcome.hits, scores, strict=True)
        ]
        outcome.hits = sorted(rescored, key=lambda hit: hit.rerank_score or 0.0, reverse=True)
        return True

    # --- Questions -------------------------------------------------------------------

    def ask(
        self, question: str, top_k: int | None = None, categories: Sequence[str] | None = None
    ) -> AnswerOutcome:
        # Guardrails (IIAPP-8): a question that tries to instruct the AI is refused;
        # every user has a per-minute limit on AI requests.
        refuse_injection(self.session, question, "question")
        limit_ai_use(self.session, "knowledge question")
        search = self.search(question, top_k, categories)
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
        guard = GuardrailLog()
        # Indirect injection: instructions inside a passage are removed first.
        shown = [
            replace(source, text=guard.neutralise(source.text, "knowledge"))
            for source in (hit.source() for hit in sources)
        ]
        chat = self.make_llm()
        llm = LlmService(self.session, chat)
        outcome = AnswerOutcome(
            search=search,
            status=AnswerStatus.ANSWERED,
            answer="",
            sources=sources,
            provider=chat.name,
            prompt_version=prompt.VERSION,
            guardrails=guard.entries,
        )

        def call(messages, purpose: str) -> str:
            try:
                response = llm.generate_structured(
                    StructuredRequest(messages, KbAnswer),
                    CallContext(purpose, prompt_version=prompt.VERSION),
                )
            except LLMError as error:
                raise RequestRejected(
                    503, f"The language model could not answer ({error.kind}): {error}"
                ) from error
            outcome.provider, outcome.model = response.provider, response.model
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

        outcome.answer = guard.check_output(answer.answer, "answer")
        guard.audit(self.session, AUDIT_ENTITY, question_id(search.query))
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
            entity_id=question_id(question),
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
