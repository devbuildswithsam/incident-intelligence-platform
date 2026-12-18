"""Retrieval metrics for one scenario: does the search find the right material? (OPS-45)

The RCA metrics say whether a report is right. These say whether the two
retrieval steps of an rca_v2 investigation (OPS-42) put the right material
in front of the model:

- **knowledge search**: are the expected sample documents (and their
  expected sections) among the first passages?
- **similar incidents**: are the expected past incidents among the first
  results?

`RetrievalProbe.measure()` runs the **same searches** the investigation runs
(the same query text from InvestigationKnowledgeService.knowledge_query, the
same similar-incident search) on the evaluation corpus, but asks for a
longer list (PROBE_DEPTH) and applies **no score floor**, so recall@5 can be
measured even though an investigation keeps at most 3 of each. For every
item it also notes whether it would survive the investigation's cut (its
top_k and its score floor): that gives "recall after the floors".

The leakage guard applies the same way as in the investigation:

- a retrieved item the guard leaves out is removed from the ranked list
  (the model would never see it);
- an expected document, section or incident whose every passage the guard
  leaves out is not counted as expected either (listed as
  `excluded_by_guard`). Otherwise a scenario would be punished for a guard
  that is doing its job.

Scenarios that expect nothing (after the guard) have no score and don't
count in the averages. The scoring itself is in metrics.py (pure functions).
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.ai.evaluation.corpus import Corpus
from app.ai.evaluation.metrics import score_ranking
from app.ai.evaluation.scenarios import ExpectedDocument, GroundTruth
from app.core.config import Settings
from app.evidence.ids import document_chunk_evidence_id
from app.evidence.knowledge_context import RetrievedItem
from app.models.knowledge import KnowledgeChunk, KnowledgeSourceType
from app.preprocessing.chunking import PATH_SEPARATOR
from app.preprocessing.redaction import Redactor
from app.repositories.knowledge_repository import KnowledgeRepository
from app.services.investigation_knowledge_service import (
    InvestigationKnowledgeService,
    incident_item,
)
from app.services.knowledge_search_service import KnowledgeSearchService, SearchStatus
from app.services.similar_incident_service import SimilarIncidentService, SimilarStatus

PROBE_DEPTH = 10  # how long a ranked list is measured (recall@5 needs at least 5)
ANY_SECTION = "(any part)"

Guard = Callable[[RetrievedItem], str | None]


def _no_llm():
    raise RuntimeError("Measuring retrieval never calls the LLM.")


def where(chunk: KnowledgeChunk) -> str:
    """The text a ground-truth section is matched against: heading path or page."""
    parts = [chunk.section or ""]
    if chunk.page:
        parts.append(f"page {chunk.page}")
    return " ".join(part for part in parts if part)


def in_section(chunk: KnowledgeChunk, section: str) -> bool:
    """Is the passage in this ground-truth section? `section` names a heading of the
    passage's heading path (a numbered "1. Confirm the pool is full" also matches
    "Confirm the pool is full"), or its page ("page 2"). Case is ignored. A whole
    heading must match, so "Renew" doesn't match a title that says "Renewing"."""
    wanted = section.strip().lower()
    if chunk.page and wanted == f"page {chunk.page}":
        return True
    headings = [h.strip().lower() for h in (chunk.section or "").split(PATH_SEPARATOR)]
    return any(
        h == wanted or (h.endswith(wanted) and h[: -len(wanted)].rstrip(". ").isdigit())
        for h in headings
        if h
    )


def section_target(file: str, section: str) -> str:
    return f"{file} § {section}"


def chunk_targets(
    file: str | None, chunk: KnowledgeChunk, expected: list[ExpectedDocument]
) -> tuple[frozenset[str], frozenset[str]]:
    """The (document-level, section-level) targets a passage covers."""
    if file is None:
        return frozenset(), frozenset()
    documents, sections = {file}, set()
    for item in expected:
        if item.file != file:
            continue
        if not item.sections:
            sections.add(section_target(file, ANY_SECTION))
        sections |= {section_target(file, s) for s in item.sections if in_section(chunk, s)}
    return frozenset(documents), frozenset(sections)


class RetrievalProbe:
    """Measures the retrieval of every scenario against one evaluation corpus."""

    def __init__(self, session: Session, corpus: Corpus, settings: Settings) -> None:
        self.session = session
        self.corpus = corpus
        self.settings = settings
        self.chunks: dict[int, list[KnowledgeChunk]] = {}
        self.document_ids: dict[str, int] = {}
        self._load_documents()
        self.incident_ids = {ref: incident_id for incident_id, (ref, _) in corpus.incidents.items()}

    def _load_documents(self) -> None:
        """Every passage of every corpus document (to apply the guard to expectations).

        Read again for each scenario: a scenario may add its own documents (OPS-90)."""
        knowledge = KnowledgeRepository(self.session)
        self.chunks = {
            document_id: self.chunks.get(document_id)
            or knowledge.chunks(self.corpus.config.id, KnowledgeSourceType.DOCUMENT, document_id)
            for document_id in self.corpus.documents
        }
        self.document_ids = {file: document_id for document_id, file in self.corpus.files.items()}

    def measure(self, truth: GroundTruth, incident_id: int, guard: Guard | None) -> dict[str, Any]:
        self._load_documents()
        documents, sections = self._documents(truth, incident_id, guard)
        return {
            "documents": documents,
            "sections": sections,
            "incidents": self._incidents(truth, incident_id, guard),
        }

    # --- knowledge search ---------------------------------------------------------------

    def _document_item(self, chunk: KnowledgeChunk, score: float = 0.0) -> RetrievedItem:
        title, _ = self.corpus.documents.get(chunk.source_id, ("", None))
        return RetrievedItem(
            evidence_id=document_chunk_evidence_id(chunk.source_id, chunk.chunk_index),
            kind="document",
            title=title,
            where=where(chunk),
            text=chunk.text,
            score=score,
            document_id=chunk.source_id,
            chunk_index=chunk.chunk_index,
        )

    def _expected_documents(
        self, truth: GroundTruth, guard: Guard | None
    ) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """Per level: the counted targets, those the guard removes, those not in the corpus."""
        levels: dict[str, dict[str, list[str]]] = {
            level: {"expected": [], "excluded_by_guard": [], "not_in_corpus": []}
            for level in ("documents", "sections")
        }
        for item in truth.expected_documents:
            document_id = self.document_ids.get(item.file)
            chunks = self.chunks.get(document_id, []) if document_id is not None else []
            targets = [("documents", item.file, chunks)]
            for section in item.sections or [ANY_SECTION]:
                matching = [c for c in chunks if section == ANY_SECTION or in_section(c, section)]
                targets.append(("sections", section_target(item.file, section), matching))
            for level, target, candidates in targets:
                if not candidates:
                    levels[level]["not_in_corpus"].append(target)
                elif guard and all(guard(self._document_item(c)) for c in candidates):
                    levels[level]["excluded_by_guard"].append(target)
                else:
                    levels[level]["expected"].append(target)
        return levels["documents"], levels["sections"]

    def _documents(
        self, truth: GroundTruth, incident_id: int, guard: Guard | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        documents, sections = self._expected_documents(truth, guard)
        query = InvestigationKnowledgeService(self.session, self.settings).knowledge_query(
            incident_id
        )
        search = KnowledgeSearchService(self.session, _no_llm, self.settings).search(
            query, top_k=PROBE_DEPTH
        )
        top_k = self.settings.investigation_rag_top_k
        floor = self.settings.investigation_rag_min_score
        ranked, guarded = [], []
        if search.status != SearchStatus.REINDEXING:
            for position, hit in enumerate(search.hits):
                item = self._document_item(hit.chunk, hit.score)
                if guard and guard(item):
                    guarded.append(item.evidence_id)
                    continue
                file = self.corpus.files.get(hit.chunk.source_id)
                doc_targets, section_targets = chunk_targets(
                    file, hit.chunk, truth.expected_documents
                )
                ranked.append(
                    {
                        "evidence_id": item.evidence_id,
                        "label": f"{file or item.title} › {hit.where}"
                        if hit.where
                        else file or item.title,
                        "score": round(hit.score, 4),
                        # The investigation cuts at top_k *before* the guard.
                        "survives": position < top_k and hit.score >= floor,
                        "relevant": bool(doc_targets & set(documents["expected"])),
                        "section_relevant": bool(section_targets & set(sections["expected"])),
                        "_documents": doc_targets,
                        "_sections": section_targets,
                    }
                )
        survives = [entry["survives"] for entry in ranked]
        documents |= score_ranking(
            [e.pop("_documents") for e in ranked], survives, documents["expected"]
        )
        sections |= score_ranking(
            [e.pop("_sections") for e in ranked], survives, sections["expected"]
        )
        documents["ranked"] = ranked
        documents["left_out_by_guard"] = guarded
        return documents, sections

    # --- similar incidents ----------------------------------------------------------------

    def _incidents(
        self, truth: GroundTruth, incident_id: int, guard: Guard | None
    ) -> dict[str, Any]:
        part: dict[str, Any] = {"expected": [], "excluded_by_guard": [], "not_in_corpus": []}
        for ref in truth.expected_incidents:
            other_id = self.incident_ids.get(ref)
            if other_id is None:
                part["not_in_corpus"].append(ref)
                continue
            # The guard judges a past incident by its indexed profile (cause, resolution).
            profile = RetrievedItem(
                evidence_id=ref,
                kind="incident",
                title=ref,
                where="",
                text=self.corpus.incidents[other_id][1],
                score=0.0,
                incident_id=other_id,
                external_ref=ref,
            )
            key = "excluded_by_guard" if guard and guard(profile) else "expected"
            part[key].append(ref)

        # No floor here (the investigation's floor is applied below, per item).
        raw = self.settings.model_copy(update={"similar_incidents_min_score": -1.0})
        outcome = SimilarIncidentService(self.session, raw).similar(incident_id, top_k=PROBE_DEPTH)
        top_k = self.settings.investigation_similar_top_k
        floor = self.settings.investigation_similar_min_score
        redactor = Redactor.from_settings(self.settings)
        ranked, guarded = [], []
        position = 0  # among the incidents the investigation's own search would list
        if outcome.status != SimilarStatus.REINDEXING:
            for similar in outcome.results:
                listed = similar.similarity >= self.settings.similar_incidents_min_score
                survives = listed and position < top_k and similar.similarity >= floor
                position += listed
                item = incident_item(similar, redactor)
                if guard and guard(item):
                    guarded.append(item.external_ref)
                    continue
                ranked.append(
                    {
                        "evidence_id": item.evidence_id,
                        "label": item.external_ref,
                        "score": round(similar.similarity, 4),
                        "survives": survives,
                        "relevant": item.external_ref in part["expected"],
                    }
                )
        part |= score_ranking(
            [{e["label"]} for e in ranked], [e["survives"] for e in ranked], part["expected"]
        )
        part["ranked"] = ranked
        part["left_out_by_guard"] = guarded
        return part
