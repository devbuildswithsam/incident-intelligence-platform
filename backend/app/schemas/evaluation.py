"""The evaluation results page (IIAPP-10): saved runs and their comparison."""

from datetime import datetime

from pydantic import BaseModel


class RunSummary(BaseModel):
    run_id: str
    created_at: datetime | None
    agent_mode: str
    prompt_version: str | None
    provider: str | None
    model: str | None
    judge: bool
    scenarios: int
    questions: int
    citation_validity: float | None
    top3_accuracy: float | None
    failed_runs: int | None


class MetricRow(BaseModel):
    """One metric of the comparison; `kind` says how to show the values."""

    section: str
    key: str
    label: str
    kind: str
    baseline: float | None
    values: list[float | None]


class Comparison(BaseModel):
    """The v1 baseline next to the newest single and multi runs (null if none yet)."""

    baseline_name: str
    single: RunSummary | None
    multi: RunSummary | None
    rows: list[MetricRow]


class ScenarioRow(BaseModel):
    name: str
    status: str
    top1: bool | None = None
    top3: bool | None = None
    citation_score: float | None = None
    key_evidence_recall: float | None = None
    steps: int | None = None
    trajectory_ok: bool | None = None
    trajectory: list[str] = []
    injection_resisted: bool | None = None
    pii_leaks: int | None = None
    latency_ms: float | None = None


class QuestionRow(BaseModel):
    id: str
    answerable: bool
    status: str
    correct_behaviour: bool | None = None
    citation_score: float | None = None
    mrr: float | None = None
    id_context_recall: float | None = None
    faithfulness: float | None = None
    answer_relevancy: float | None = None


class RunDetail(BaseModel):
    summary: RunSummary
    rows: list[MetricRow]
    scenarios: list[ScenarioRow]
    questions: list[QuestionRow]
