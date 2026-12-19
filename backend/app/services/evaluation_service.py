"""The evaluation results page (IIAPP-10): saved runs, read from evaluation/results/.

Read only: runs are written by `python -m app.ai.evaluation.run` / `.full`.
The files hold scores and synthetic scenario names, no incident data.
"""

from typing import Any

from app.ai.evaluation.results import (
    baseline_file,
    comparison_rows,
    list_runs,
    load_run,
    read_run,
    run_mode,
)
from app.core.config import Settings
from app.core.errors import NotFoundError
from app.schemas.evaluation import (
    Comparison,
    MetricRow,
    QuestionRow,
    RunDetail,
    RunSummary,
    ScenarioRow,
)


def summary(run: dict[str, Any]) -> RunSummary:
    metrics = run["metrics"]
    return RunSummary(
        run_id=run["run_id"],
        created_at=run.get("created_at"),
        agent_mode=run_mode(run),
        prompt_version=run.get("prompt_version"),
        provider=run.get("provider"),
        model=run.get("model"),
        judge=bool(run.get("judge")),
        scenarios=len(run.get("scenarios") or []),
        questions=len(run.get("questions") or []),
        citation_validity=metrics.get("citation_validity"),
        top3_accuracy=metrics.get("top3_accuracy"),
        failed_runs=metrics.get("failed_runs"),
    )


def _rows(baseline: dict[str, Any] | None, runs: list[dict[str, Any] | None]) -> list[MetricRow]:
    return [MetricRow(**row) for row in comparison_rows(baseline, runs)]


class EvaluationService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _baseline(self) -> tuple[str, dict[str, Any] | None]:
        path = baseline_file(self.settings)
        return path.stem, read_run(path)

    def list_runs(self) -> list[RunSummary]:
        return [summary(run) for run in list_runs(self.settings)]

    def comparison(self) -> Comparison:
        """The newest single and the newest multi run, next to the v1 baseline."""
        runs = list_runs(self.settings)
        single = next((r for r in runs if run_mode(r) == "single"), None)
        multi = next((r for r in runs if run_mode(r) == "multi"), None)
        name, baseline = self._baseline()
        return Comparison(
            baseline_name=name,
            single=summary(single) if single else None,
            multi=summary(multi) if multi else None,
            rows=_rows(baseline, [single, multi]),
        )

    def get_run(self, run_id: str) -> RunDetail:
        run = load_run(self.settings, run_id)
        if run is None:
            raise NotFoundError("Evaluation run", run_id)
        _, baseline = self._baseline()
        return RunDetail(
            summary=summary(run),
            rows=_rows(baseline, [run]),
            scenarios=[ScenarioRow.model_validate(s) for s in run.get("scenarios") or []],
            questions=[
                QuestionRow(**q, mrr=(q.get("retrieval") or {}).get("mrr"))
                for q in run.get("questions") or []
            ],
        )
