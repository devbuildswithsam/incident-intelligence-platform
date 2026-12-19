"""The golden dataset and evaluation runs in LangSmith (IIAPP-9, ADR 0029).

`sync_dataset` keeps a LangSmith dataset in step with the repository: one
example per scenario (the incident as the system sees it, and the planted root
cause) and one per golden question (the question and its reference answer).
Each example has a stable ID derived from its name, so syncing twice updates
instead of duplicating. The repository stays the source of truth.

`upload_experiment` records one evaluation run as a LangSmith experiment on that
dataset: a run per example, with its scores as feedback, so runs (single vs
multi, one prompt vs another) can be compared side by side in LangSmith.

Redacted text only: the client is tracing.py's, which runs the redactor over
every input and output before anything leaves the process. Off unless
LANGSMITH_TRACING=true and LANGSMITH_API_KEY are set.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import langsmith

from app.ai.evaluation.questions import GoldenQuestion
from app.ai.evaluation.scenarios import EvaluationScenario
from app.ai.llm.tracing import _client, scrub, tracing_enabled
from app.core.config import Settings

DATASET = "incident-intelligence-golden"
NAMESPACE = uuid.UUID("6f0c3f0e-2b7e-4b8a-9a52-1d0f3c9e5a10")  # for stable example IDs

# Per scenario / question, the scores recorded as feedback (key in the run's JSON).
SCENARIO_SCORES = ("top1", "top3", "citation_score", "key_evidence_recall", "trajectory_ok")
QUESTION_SCORES = (
    "correct_behaviour",
    "citation_score",
    "id_context_precision",
    "id_context_recall",
    "faithfulness",
    "answer_relevancy",
    "context_precision",
    "context_recall",
)


def example_id(kind: str, name: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{kind}:{name}")


def client(settings: Settings) -> langsmith.Client:
    if not tracing_enabled(settings):
        raise RuntimeError("Set LANGSMITH_TRACING=true and LANGSMITH_API_KEY to use LangSmith.")
    assert settings.langsmith_api_key is not None
    return _client(settings.langsmith_api_key.get_secret_value(), settings.langsmith_endpoint)


def examples(
    scenarios: Sequence[EvaluationScenario], questions: Sequence[GoldenQuestion]
) -> list[dict[str, Any]]:
    """The golden dataset as LangSmith examples (redacted)."""
    items = []
    for scenario in scenarios:
        truth, incident = scenario.ground_truth, scenario.incident
        items.append(
            {
                "id": example_id("scenario", scenario.name),
                "inputs": {"title": incident.title, "description": incident.description},
                "outputs": {
                    "root_cause": truth.root_cause,
                    "insufficient_evidence": truth.insufficient_evidence,
                },
                "metadata": {
                    "kind": "scenario",
                    "name": scenario.name,
                    "failure_type": truth.failure_type.value,
                },
            }
        )
    for question in questions:
        items.append(
            {
                "id": example_id("question", question.id),
                "inputs": {"question": question.question},
                "outputs": {
                    "reference": question.reference,
                    "sources": [
                        {"file": e.file, "sections": e.sections} for e in question.expected
                    ],
                },
                "metadata": {"kind": "question", "name": question.id},
            }
        )
    return [scrub(item) | {"id": item["id"]} for item in items]


def sync_dataset(
    ls: langsmith.Client,
    scenarios: Sequence[EvaluationScenario],
    questions: Sequence[GoldenQuestion],
) -> tuple[uuid.UUID, int, int]:
    """Create or update the dataset. Returns (dataset id, created, updated)."""
    if ls.has_dataset(dataset_name=DATASET):
        dataset = ls.read_dataset(dataset_name=DATASET)
    else:
        dataset = ls.create_dataset(
            DATASET, description="Incident Intelligence golden dataset (evaluation/ in the repo)"
        )
    existing = {example.id for example in ls.list_examples(dataset_id=dataset.id)}
    wanted = examples(scenarios, questions)
    new = [item for item in wanted if item["id"] not in existing]
    for item in wanted:
        if item["id"] in existing:
            ls.update_example(
                item["id"],
                inputs=item["inputs"],
                outputs=item["outputs"],
                metadata=item["metadata"],
            )
    if new:
        ls.create_examples(dataset_id=dataset.id, examples=new)
    return dataset.id, len(new), len(wanted) - len(new)


def _score(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int | float):
        return float(value)
    return None


def upload_experiment(ls: langsmith.Client, dataset_id: uuid.UUID, run: dict[str, Any]) -> str:
    """Record one evaluation run as an experiment on the dataset. Returns its name."""
    name = f"{run['agent_mode']}-{run['prompt_version']}-{run['run_id']}"
    ls.create_project(
        name,
        reference_dataset_id=dataset_id,
        metadata={
            "agent_mode": run["agent_mode"],
            "prompt_version": run["prompt_version"],
            "provider": run["provider"],
            "model": run["model"],
            "run_id": run["run_id"],
        },
    )
    now = datetime.now(UTC)
    items = [("scenario", s["name"], s, SCENARIO_SCORES) for s in run["scenarios"]]
    items += [("question", q["id"], q, QUESTION_SCORES) for q in run.get("questions", [])]
    for kind, key, result, score_keys in items:
        run_id = uuid.uuid4()
        outputs = scrub({k: v for k, v in result.items() if k in (*score_keys, "status")})
        ls.create_run(
            name=f"{kind}:{key}",
            inputs={"name": key},
            run_type="chain",
            project_name=name,
            id=run_id,
            reference_example_id=example_id(kind, key),
            outputs=outputs,
            start_time=now,
            end_time=now,
        )
        for score_key in score_keys:
            score = _score(result.get(score_key))
            if score is not None:
                ls.create_feedback(run_id, key=score_key, score=score)
    return name
