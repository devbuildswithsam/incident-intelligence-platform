"""Knowledge for an investigation: documents and similar past incidents (OPS-42, ADR 0013).

The investigation job (rca_v2) calls this in two steps, before it builds the
evidence pack:

**search_knowledge(incident_id)**
    Searches the knowledge base (KnowledgeSearchService, OPS-40) with a text
    built from the incident and its top error templates. Different relevance
    rule than a user's question: no keyword-coverage check (the search text is
    long; no passage contains most of its words), only a score floor
    (INVESTIGATION_RAG_MIN_SCORE) and a cap (INVESTIGATION_RAG_TOP_K).

**similar_incidents(incident_id)**
    SimilarIncidentService (OPS-41) as is (resolution boost, the incident
    itself left out), capped at INVESTIGATION_SIMILAR_TOP_K, then a stricter
    floor: similarity at least INVESTIGATION_SIMILAR_MIN_SCORE.
    Each incident becomes a short redacted text: title, system, confirmed root
    cause and validated resolution.

Retrieval is a help, never a requirement: a failure (the embedder is down,
the index is being rebuilt, the knowledge base is empty, any other error)
is returned as status "skipped" or "none_found" with a plain message, and
the investigation goes on with the log evidence alone.

`guard(item)` can leave out items (it returns the reason, or None to keep
it). Only the evaluation runner uses it, to keep a scenario's own answer out
of its evidence (see app/ai/evaluation/run.py).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.embeddings import EmbeddingProvider
from app.ai.providers import LLMProvider
from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.evidence.incident_profile import clip
from app.evidence.knowledge_context import RetrievedItem, retrieval_query
from app.models.knowledge import EmbeddingConfig
from app.preprocessing.redaction import Redactor
from app.repositories.error_group_repository import ErrorGroupRepository
from app.repositories.incident_repository import IncidentRepository
from app.services.knowledge_search_service import KnowledgeSearchService, SearchStatus
from app.services.similar_incident_service import (
    SimilarIncident,
    SimilarIncidentService,
    SimilarStatus,
)

logger = logging.getLogger(__name__)

OK = "ok"
NONE_FOUND = "none_found"
SKIPPED = "skipped"

MAX_ROOT_CAUSE = 300
MAX_RESOLUTION = 400

# Decides whether a retrieved item may be used: the reason to leave it out, or None.
Guard = Callable[[RetrievedItem], str | None]


@dataclass
class RetrievalResult:
    """What one retrieval step found. JSON-friendly via to_json() (job state, API)."""

    status: str  # ok, none_found or skipped
    message: str
    query: str | None = None  # redacted (knowledge search only)
    items: list[RetrievedItem] = field(default_factory=list)
    excluded: list[dict[str, str]] = field(default_factory=list)  # {evidence_id, reason}

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "query": self.query,
            "items": [item.to_json() for item in self.items],
            "excluded": self.excluded,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "RetrievalResult":
        return cls(
            status=data["status"],
            message=data["message"],
            query=data.get("query"),
            items=[RetrievedItem.from_json(item) for item in data.get("items", [])],
            excluded=list(data.get("excluded", [])),
        )


def _no_llm() -> LLMProvider:
    raise RuntimeError("An investigation's knowledge search never calls the LLM itself.")


def incident_item(similar: SimilarIncident, redactor: Redactor) -> RetrievedItem:
    """A similar past incident as a retrieved item: a short redacted text with its
    title, system, confirmed root cause and validated resolution."""
    other = similar.incident
    title = f"{other.external_ref}: {redactor.redact(other.title).text}"
    cause = similar.root_cause
    lines = [
        f"Title: {redactor.redact(other.title).text}",
        f"System: {redactor.redact(other.affected_system).text} ({other.category.value})",
        f"Similarity: {similar.similarity:.2f}",
    ]
    if cause is not None:
        text = cause.title.strip().rstrip(".")
        if cause.description and cause.description.strip():
            text = f"{text}. {cause.description.strip()}"
        lines.append(f"Confirmed root cause: {clip(redactor.redact(text).text, MAX_ROOT_CAUSE)}")
    else:
        lines.append("Confirmed root cause: none recorded")
    if similar.resolution is not None:
        resolution = clip(redactor.redact(similar.resolution.text).text, MAX_RESOLUTION)
        lines.append(f"Validated resolution: {resolution}")
    else:
        lines.append("Validated resolution: none recorded")
    return RetrievedItem(
        evidence_id=similar.evidence_id,
        kind="incident",
        title=title,
        where="",
        text="\n".join(lines),
        score=similar.score,
        incident_id=other.id,
        external_ref=other.external_ref,
        has_resolution=similar.resolution is not None,
    )


class InvestigationKnowledgeService:
    def __init__(
        self,
        session: Session,
        settings: Settings | None = None,
        embedder_for: Callable[[EmbeddingConfig], EmbeddingProvider] | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.embedder_for = embedder_for
        self.incidents = IncidentRepository(session)

    # --- Knowledge base -----------------------------------------------------------------

    def search_knowledge(self, incident_id: int, guard: Guard | None = None) -> RetrievalResult:
        try:
            return self._search_knowledge(incident_id, guard)
        except Exception as error:  # never fail the investigation for this
            return self._skipped("knowledge search", error)

    def knowledge_query(self, incident_id: int) -> str:
        """The search text for an incident: title, system, description and its top
        error templates, redacted before it is clipped (OPS-57; the search redacts
        it again). The evaluation's retrieval metrics (OPS-45) use the same text."""
        incident = self._incident(incident_id)
        groups = ErrorGroupRepository(self.session).list_for_incident(incident.id, 5)
        return retrieval_query(
            incident.title,
            incident.affected_system,
            incident.description or "",
            [group.template for group in groups],
            Redactor.from_settings(self.settings),
        )

    def _search_knowledge(self, incident_id: int, guard: Guard | None) -> RetrievalResult:
        query = self.knowledge_query(incident_id)
        search = KnowledgeSearchService(
            self.session, _no_llm, self.settings, embedder_for=self.embedder_for
        ).search(query, top_k=self.settings.investigation_rag_top_k)
        result = RetrievalResult(status=NONE_FOUND, message="", query=search.query)

        if search.status == SearchStatus.REINDEXING:
            result.status, result.message = SKIPPED, f"Skipped: {search.message}"
            return result
        if search.config is None or not search.hits:
            result.message = "None found: the knowledge base has no searchable documents yet."
            return result

        floor = self.settings.investigation_rag_min_score
        for hit in search.hits:
            if hit.score < floor:
                continue
            item = RetrievedItem(
                evidence_id=hit.evidence_id,
                kind="document",
                title=hit.document.title,
                where=hit.where,
                text=hit.chunk.text,  # stored redacted
                score=hit.score,
                document_id=hit.document.id,
                chunk_index=hit.chunk.chunk_index,
            )
            self._keep(result, item, guard)

        if result.items:
            result.status = OK
            result.message = (
                f"Found {len(result.items)} passage(s): "
                + ", ".join(f"{i.evidence_id} ({i.score:.2f})" for i in result.items)
                + "."
            )
        else:
            best = max(hit.score for hit in search.hits)
            result.message = (
                f"None found: no passage reached the minimum score {floor:g} (best {best:.2f})."
            )
        self._mention_excluded(result)
        return result

    # --- Similar incidents ----------------------------------------------------------------

    def similar_incidents(self, incident_id: int, guard: Guard | None = None) -> RetrievalResult:
        try:
            return self._similar_incidents(incident_id, guard)
        except Exception as error:
            return self._skipped("similar incident search", error)

    def _similar_incidents(self, incident_id: int, guard: Guard | None) -> RetrievalResult:
        self._incident(incident_id)
        outcome = SimilarIncidentService(
            self.session, self.settings, embedder_for=self.embedder_for
        ).similar(incident_id, top_k=self.settings.investigation_similar_top_k)
        result = RetrievalResult(status=NONE_FOUND, message="")
        if outcome.status == SimilarStatus.REINDEXING:
            result.status, result.message = SKIPPED, f"Skipped: {outcome.message}"
            return result

        redactor = Redactor.from_settings(self.settings)
        floor = self.settings.investigation_similar_min_score
        weak = [s for s in outcome.results if s.similarity < floor]
        for similar in outcome.results:
            if similar.similarity < floor:
                continue
            item = incident_item(similar, redactor)
            self._keep(result, item, guard)

        if result.items:
            result.status = OK
            result.message = (
                f"Found {len(result.items)} similar incident(s): "
                + ", ".join(f"{i.external_ref} ({i.score:.2f})" for i in result.items)
                + "."
            )
        elif weak:
            best = max(s.similarity for s in weak)
            result.message = (
                f"None found: no incident reached the minimum similarity {floor:g} "
                f"(best {best:.2f})."
            )
        else:
            reason = outcome.message or "no other incident is similar enough"
            result.message = f"None found: {reason}"
        self._mention_excluded(result)
        return result

    # --- Internals --------------------------------------------------------------------------

    def _incident(self, incident_id: int):
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        return incident

    @staticmethod
    def _keep(result: RetrievalResult, item: RetrievedItem, guard: Guard | None) -> None:
        reason = guard(item) if guard else None
        if reason:
            result.excluded.append({"evidence_id": item.evidence_id, "reason": reason})
        else:
            result.items.append(item)

    @staticmethod
    def _mention_excluded(result: RetrievalResult) -> None:
        if result.excluded:
            result.message += f" {len(result.excluded)} left out by the evaluation guard."

    def _skipped(self, what: str, error: Exception) -> RetrievalResult:
        if isinstance(error, SQLAlchemyError):
            self.session.rollback()  # the session can't be used until then
        if isinstance(error, RequestRejected):
            reason = error.message
        else:
            reason = f"{type(error).__name__}: {error}"
            logger.warning("Investigation %s failed", what, exc_info=error)
        return RetrievalResult(
            status=SKIPPED,
            message=f"Skipped: the {what} failed ({clip(reason, 300)}). "
            "The investigation continues with the log evidence.",
        )
