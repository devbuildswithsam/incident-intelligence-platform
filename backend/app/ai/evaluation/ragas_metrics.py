"""Ragas metrics for knowledge-base answers (IIAPP-9, ADR 0022).

- **ID-based context precision and recall** (Ragas's non-LLM versions): did the
  passages shown to the model come from the expected sections? Offline and
  free, so they run on every evaluation.
- **Faithfulness, answer relevancy, context precision and context recall**
  (Ragas's LLM metrics): need a judge model, EVAL_JUDGE_PROVIDER and
  EVAL_JUDGE_MODEL (a local Ollama model is free). With the mock judge they
  are None ("n/a"): a mock can't grade an answer.

Ragas is in the optional `eval` dependency group (`uv sync --group eval`); the
API image doesn't have it. Without it every Ragas score is None.

Only redacted text reaches the judge: the question and the passages were
redacted before they were stored, the answer passed the output guardrail, and
`RagasJudge` runs the redactor over every prompt once more anyway.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import HumanMessage
from pydantic import BaseModel

from app.ai.embeddings import EmbeddingProvider
from app.ai.llm import ChatLlm
from app.ai.llm.client import failed_generation
from app.ai.rca_parsing import extract_json
from app.preprocessing.redaction import Redactor

try:  # the optional `eval` dependency group
    from ragas.dataset_schema import SingleTurnSample
    from ragas.embeddings.base import BaseRagasEmbedding
    from ragas.llms.base import InstructorBaseRagasLLM
    from ragas.metrics import _IDBasedContextPrecision, _IDBasedContextRecall
    from ragas.metrics.collections import (
        AnswerRelevancy,
        ContextPrecision,
        ContextRecall,
        Faithfulness,
    )

    RAGAS = True
except ImportError:  # pragma: no cover - the API image
    RAGAS = False
    InstructorBaseRagasLLM = BaseRagasEmbedding = object  # type: ignore[assignment,misc]

LLM_METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")
ID_METRICS = ("id_context_precision", "id_context_recall")


class RagasJudge(InstructorBaseRagasLLM):  # type: ignore[misc,valid-type]
    """Our configured judge model (any LangChain chat model) as a Ragas LLM.

    Ragas asks for a Pydantic model per prompt; LangChain's structured output
    gives exactly that, with the method that suits the provider."""

    def __init__(self, llm: ChatLlm) -> None:
        self.llm = llm

    def _runnable(self, response_model: type[BaseModel]):
        return self.llm.chat_model.with_structured_output(response_model, method=self.llm.method)

    @staticmethod
    def _messages(prompt: str) -> list[HumanMessage]:
        return [HumanMessage(Redactor.from_settings().redact(prompt).text)]

    def generate[M: BaseModel](self, prompt: str, response_model: type[M]) -> M:
        try:
            return self._runnable(response_model).invoke(self._messages(prompt))
        except Exception as error:
            return _recovered(error, response_model)

    async def agenerate[M: BaseModel](self, prompt: str, response_model: type[M]) -> M:
        try:
            return await self._runnable(response_model).ainvoke(self._messages(prompt))
        except Exception as error:
            return _recovered(error, response_model)


def _recovered[M: BaseModel](error: Exception, response_model: type[M]) -> M:
    """Groq refuses an answer that skipped its tool call but returns the answer
    as `failed_generation` (the IIAPP-12 quirk): use it when it fits the model."""
    text = failed_generation(error)
    if text is None:
        raise error
    try:
        return response_model.model_validate_json(extract_json(text))
    except ValueError:
        raise error from None


class RagasEmbedder(BaseRagasEmbedding):  # type: ignore[misc,valid-type]
    """Our embedding provider as a Ragas embedder (for answer relevancy)."""

    def __init__(self, provider: EmbeddingProvider) -> None:
        self.provider = provider

    def embed_text(self, text: str, **kwargs: Any) -> list[float]:
        return self.provider.embed_query(text).vectors[0]

    async def aembed_text(self, text: str, **kwargs: Any) -> list[float]:
        return self.embed_text(text)


@dataclass
class RagSample:
    """One question, as Ragas sees it. All text redacted."""

    question: str
    answer: str
    contexts: list[str]  # the passages the model was shown
    context_ids: list[str]  # their evidence IDs
    reference: str  # the hand-written answer
    reference_ids: list[str]  # the evidence IDs of the expected sections


def _run(coroutine):
    return asyncio.run(coroutine)


def id_scores(sample: RagSample) -> dict[str, float | None]:
    """Ragas's ID-based context precision and recall (offline). None without Ragas,
    or when the question expects no passage (there is nothing to recall)."""
    if not RAGAS or not sample.reference_ids:
        return dict.fromkeys(ID_METRICS)
    turn = SingleTurnSample(
        retrieved_context_ids=sample.context_ids or [""],
        reference_context_ids=sample.reference_ids,
    )
    return {
        "id_context_precision": round(
            float(_run(_IDBasedContextPrecision().single_turn_ascore(turn))), 4
        ),
        "id_context_recall": round(
            float(_run(_IDBasedContextRecall().single_turn_ascore(turn))), 4
        ),
    }


def llm_scores(
    sample: RagSample, judge: RagasJudge | None, embedder: RagasEmbedder | None
) -> dict[str, float | None]:
    """Ragas's four LLM metrics, or None each without a judge (or for a question
    with no answer in the knowledge base, or one the system didn't answer)."""
    if not RAGAS or judge is None or not sample.contexts or not sample.reference_ids:
        return dict.fromkeys(LLM_METRICS)

    async def score() -> dict[str, float | None]:
        results: dict[str, float | None] = {}
        metrics: Sequence[tuple[str, Any, dict[str, Any]]] = (
            (
                "faithfulness",
                Faithfulness(llm=judge),
                {
                    "user_input": sample.question,
                    "response": sample.answer,
                    "retrieved_contexts": sample.contexts,
                },
            ),
            (
                "answer_relevancy",
                AnswerRelevancy(llm=judge, embeddings=embedder) if embedder else None,
                {"user_input": sample.question, "response": sample.answer},
            ),
            (
                "context_precision",
                ContextPrecision(llm=judge),
                {
                    "user_input": sample.question,
                    "reference": sample.reference,
                    "retrieved_contexts": sample.contexts,
                },
            ),
            (
                "context_recall",
                ContextRecall(llm=judge),
                {
                    "user_input": sample.question,
                    "retrieved_contexts": sample.contexts,
                    "reference": sample.reference,
                },
            ),
        )
        for name, metric, inputs in metrics:
            if metric is None:
                results[name] = None
                continue
            try:
                results[name] = round(float((await metric.ascore(**inputs)).value), 4)
            except Exception:  # a judge that fails one metric doesn't stop the run
                results[name] = None
        return results

    return _run(score())
