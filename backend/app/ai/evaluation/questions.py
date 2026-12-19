"""The golden knowledge-base questions (IIAPP-9): retrieval and answer quality.

evaluation/questions/questions.yaml holds questions written from the sample
documents, each with the sections that answer it and a reference answer (or
none: the knowledge base can't answer it). For each question, on the same
evaluation corpus as the scenarios:

1. **retrieval**: the search ranks PROBE_DEPTH passages; hit rate@k, MRR and
   nDCG@k at section level (the same scoring as the scenarios, metrics.py);
2. **answer**: `KnowledgeSearchService.ask`, exactly as the API answers, with
   the configured model; was it answered (or, without an answer in the
   knowledge base, declined), and were its citations valid;
3. **Ragas** (ragas_metrics.py): ID-based context precision and recall always;
   faithfulness, answer relevancy, context precision and recall with a judge.
"""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.ai.embeddings import embedding_provider_for
from app.ai.evaluation.corpus import Corpus
from app.ai.evaluation.metrics import NDCG_K, RECALL_KS, _mean, _share, score_ranking
from app.ai.evaluation.ragas_metrics import (
    ID_METRICS,
    LLM_METRICS,
    RagasEmbedder,
    RagasJudge,
    RagSample,
    id_scores,
    llm_scores,
)
from app.ai.evaluation.retrieval import ANY_SECTION, PROBE_DEPTH, chunk_targets, section_target
from app.ai.evaluation.scenarios import ExpectedDocument
from app.ai.llm import ChatLlm
from app.core.config import Settings
from app.evidence.ids import document_chunk_evidence_id
from app.models.knowledge import KnowledgeSourceType
from app.repositories.knowledge_repository import KnowledgeRepository
from app.services.knowledge_search_service import AnswerStatus, KnowledgeSearchService


class GoldenQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9-]+$")
    question: str = Field(min_length=5)
    expected: list[ExpectedDocument]
    reference: str = Field(min_length=5)


def load_questions(path: Path) -> list[GoldenQuestion]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    questions = [GoldenQuestion.model_validate(item) for item in data["questions"]]
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: duplicate question ids")
    return questions


class QuestionProbe:
    """Asks every golden question against one evaluation corpus."""

    def __init__(
        self,
        session: Session,
        corpus: Corpus,
        settings: Settings,
        answer_llm: ChatLlm,
        judge_llm: ChatLlm | None,
    ) -> None:
        self.session = session
        self.corpus = corpus
        self.settings = settings
        self.answer_llm = answer_llm
        self.judge = RagasJudge(judge_llm) if judge_llm is not None else None
        config = corpus.config
        self.embedder = RagasEmbedder(
            embedding_provider_for(
                corpus.settings or settings,
                provider=config.provider,
                base_url=config.base_url,
                model=config.model,
                dimension=config.dimension,
            )
        )
        self.document_ids = {file: document_id for document_id, file in corpus.files.items()}

    def _service(self) -> KnowledgeSearchService:
        return KnowledgeSearchService(self.session, lambda: self.answer_llm, self.settings)

    def _reference_ids(self, question: GoldenQuestion) -> tuple[list[str], set[str]]:
        """The evidence IDs of every passage in the expected sections, and the
        section targets they make."""
        knowledge = KnowledgeRepository(self.session)
        ids, targets = [], set()
        for expected in question.expected:
            document_id = self.document_ids.get(expected.file)
            if document_id is None:
                raise ValueError(f"{question.id}: {expected.file} is not a sample document")
            sections = expected.sections or [ANY_SECTION]
            targets |= {section_target(expected.file, s) for s in sections}
            for chunk in knowledge.chunks(
                self.corpus.config.id, KnowledgeSourceType.DOCUMENT, document_id
            ):
                _, covered = chunk_targets(expected.file, chunk, question.expected)
                if covered:
                    ids.append(document_chunk_evidence_id(chunk.source_id, chunk.chunk_index))
        return ids, targets

    def measure(self, question: GoldenQuestion) -> dict[str, Any]:
        reference_ids, expected = self._reference_ids(question)
        service = self._service()
        search = service.search(question.question, top_k=PROBE_DEPTH)
        ranked = [
            chunk_targets(self.corpus.files.get(hit.chunk.source_id), hit.chunk, question.expected)[
                1
            ]
            for hit in search.hits
        ]
        retrieval = score_ranking(ranked, [hit.relevant for hit in search.hits], expected)

        outcome = service.ask(question.question)
        answered = outcome.status == AnswerStatus.ANSWERED
        sample = RagSample(
            question=outcome.search.query,
            answer=outcome.answer,
            contexts=[hit.chunk.text for hit in outcome.sources],
            context_ids=[hit.evidence_id for hit in outcome.sources],
            reference=question.reference,
            reference_ids=reference_ids,
        )
        return {
            "id": question.id,
            "answerable": bool(question.expected),
            "status": str(outcome.status),
            # Answered when there is an answer; declined when there isn't.
            "correct_behaviour": answered if question.expected else not answered,
            "citation_score": outcome.citation_score,
            "sources": sample.context_ids,
            "expected_sources": reference_ids,
            "retrieval": {k: v for k, v in retrieval.items() if v is not None} if expected else {},
            **id_scores(sample),
            **llm_scores(sample if answered else _unanswered(sample), self.judge, self.embedder),
        }


def _unanswered(sample: RagSample) -> RagSample:
    """No LLM scores for an answer the system didn't give."""
    return RagSample(sample.question, sample.answer, [], [], sample.reference, [])


RETRIEVAL_KEYS = (
    *(f"hit@{k}" for k in RECALL_KS),
    "mrr",
    f"ndcg@{NDCG_K}",
)


def question_scorecard(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The questions' headline numbers (means over the questions that count)."""
    answerable = [r for r in results if r["answerable"]]
    card: dict[str, Any] = {
        "questions": len(results),
        "rag_answered_rate": _share(r["correct_behaviour"] for r in answerable),
        "rag_declined_rate": _share(r["correct_behaviour"] for r in results if not r["answerable"]),
        "rag_citation_validity": _mean(r["citation_score"] for r in answerable),
    }
    for key in RETRIEVAL_KEYS:
        card[f"rag_{key}"] = _mean(r["retrieval"].get(key) for r in answerable)
    for key in (*ID_METRICS, *LLM_METRICS):
        card[f"ragas_{key}"] = _mean(r.get(key) for r in answerable)
    return card
