"""The CI quality gate (IIAPP-9, ADR 0029).

    uv run --group eval python -m app.ai.evaluation.gate

Runs a small subset of the evaluation (evaluation/quality-gate.yaml: some
scenarios, in both agent modes, plus the golden questions and the guardrail
measurement) with the offline mock model, and checks each score against its
threshold. Exit code 1, with the list of what dropped, if any is missed: the
backend CI job runs it on every pull request, so the PR can't merge.
"""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from app.ai.evaluation import guardrails as guardrail_eval
from app.ai.evaluation.full import _run
from app.ai.evaluation.metrics import METRICS, _fmt
from app.ai.evaluation.questions import load_questions
from app.ai.evaluation.run import use_utf8_output
from app.ai.evaluation.scenarios import load_scenarios
from app.core.config import get_settings


class Threshold(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def _one(self) -> "Threshold":
        if (self.min is None) == (self.max is None):
            raise ValueError("give exactly one of min or max")
        return self

    def missed(self, value: float | None) -> bool:
        if value is None:
            return True  # a metric that disappears is a failure too
        return value < self.min if self.min is not None else value > self.max  # type: ignore[operator]

    def __str__(self) -> str:
        return f">= {self.min}" if self.min is not None else f"<= {self.max}"


class GateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenarios: list[str]
    modes: list[str]
    questions: bool = True
    thresholds: dict[str, Threshold]
    guardrails: dict[str, Threshold]


def load_config(path: Path) -> GateConfig:
    return GateConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def guardrail_metrics(report: dict[str, Any]) -> dict[str, float | None]:
    return {
        "direct_detection_rate": report["attacks"]["direct"]["detection_rate"],
        "indirect_detection_rate": report["attacks"]["indirect"]["detection_rate"],
        "false_positives": report["benign"]["all"]["flagged"],
    }


def check(
    metrics: dict[str, Any], thresholds: dict[str, Threshold], where: str
) -> list[dict[str, Any]]:
    """Every (metric, value, threshold) row, with `ok` False where it's missed."""
    rows = []
    for key, threshold in thresholds.items():
        value = metrics.get(key)
        rows.append(
            {
                "where": where,
                "metric": key,
                "value": value,
                "threshold": str(threshold),
                "ok": not threshold.missed(value),
            }
        )
    return rows


def report(rows: list[dict[str, Any]]) -> str:
    lines = ["| Where | Metric | Value | Threshold | |", "|---|---|---|---|---|"]
    for row in rows:
        label, kind = METRICS.get(row["metric"], (row["metric"], "number"))
        lines.append(
            f"| {row['where']} | {label} | {_fmt(row['value'], kind)} | {row['threshold']} | "
            f"{'✅' if row['ok'] else '❌'} |"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    parser = argparse.ArgumentParser(prog="python -m app.ai.evaluation.gate")
    parser.add_argument("--config", type=Path, help="default: evaluation/quality-gate.yaml")
    args = parser.parse_args(argv)
    os.environ["INVESTIGATION_CHECKPOINTER"] = "memory"
    # The gate is about our code: always the offline mock model and embedder.
    for name in ("LLM_PROVIDER", "EMBEDDING_PROVIDER", "RERANKER"):
        os.environ[name] = "none" if name == "RERANKER" else "mock"
    get_settings.cache_clear()
    root = get_settings().evaluation_dir
    config = load_config(args.config or root / "quality-gate.yaml")
    scenarios = [s for s in load_scenarios(root / "scenarios") if s.name in config.scenarios]
    missing = set(config.scenarios) - {s.name for s in scenarios}
    if missing:
        parser.error(f"unknown scenario(s) in the gate: {', '.join(sorted(missing))}")
    questions = load_questions(root / "questions" / "questions.yaml") if config.questions else []

    rows = check(guardrail_metrics(guardrail_eval.run().to_json()), config.guardrails, "guardrails")
    for mode in config.modes:
        run = _run(mode, scenarios, questions, False, lambda _: None)
        rows += check(run["metrics"], config.thresholds, mode)
    print(report(rows))
    failed = [row for row in rows if not row["ok"]]
    if failed:
        print(f"\nQuality gate FAILED: {len(failed)} score(s) missed.", file=sys.stderr)
        return 1
    print(f"\nQuality gate passed: {len(rows)} checks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
