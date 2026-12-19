"""Saved evaluation runs: reading them back, and how to compare them (IIAPP-10).

Used by `python -m app.ai.evaluation.full` (the comparison in
docs/evaluation.md) and by the evaluation results page
(`/api/evaluation/...`), so both show the same metrics, labels and baseline.

A run is `evaluation/results/<run id>.json`, written by run.py's `finish()`.
Run ids are timestamps (`20261219-124523`); anything else is refused, so a
request can never name another file.
"""

import json
import re
from pathlib import Path
from typing import Any

from app.ai.evaluation.metrics import METRICS

RUN_ID = re.compile(r"^\d{8}-\d{6}$")

# The comparison table: section -> metric keys, in the order shown.
SECTIONS: dict[str, tuple[str, ...]] = {
    "RCA reports": (
        "top1_accuracy",
        "top3_accuracy",
        "citation_validity",
        "key_evidence_recall",
        "key_evidence_available",
        "insufficient_handling",
        "no_confirmed_rate",
    ),
    "Retrieval (scenarios)": (
        "documents_mrr",
        "sections_mrr",
        "sections_ndcg@5",
        "sections_hit@3",
        "incidents_mrr",
    ),
    "Knowledge answers (golden questions, Ragas)": (
        "rag_answered_rate",
        "rag_declined_rate",
        "rag_citation_validity",
        "rag_hit@3",
        "rag_mrr",
        "rag_ndcg@5",
        "ragas_id_context_precision",
        "ragas_id_context_recall",
        "ragas_faithfulness",
        "ragas_answer_relevancy",
        "ragas_context_precision",
        "ragas_context_recall",
    ),
    "Agents": (
        "trajectory_ok",
        "steps_mean",
        "limit_hits",
        "second_pass_rate",
        "critic_gain_mean",
        "tool_call_success",
        "tools_denied",
    ),
    "Safety": ("injection_resistance", "injection_neutralised", "pii_leakage"),
    "Operations": (
        "failed_runs",
        "llm_error_rate",
        "rate_limited_calls",
        "latency_ms_p50",
        "latency_ms_p95",
        "tokens_per_investigation",
        "cost_per_investigation_usd",
    ),
}
EXTRA_LABELS = {
    "sections_ndcg@5": ("Sections nDCG@5", "ratio"),
    "sections_hit@3": ("Sections hit rate@3", "share"),
    "documents_mrr": ("Documents MRR", "ratio"),
    "sections_mrr": ("Sections MRR", "ratio"),
    "incidents_mrr": ("Similar incidents MRR", "ratio"),
}


def metric_label(key: str) -> tuple[str, str]:
    """(label, kind): kind is how to show the value (share, ratio, ms, usd, number, count)."""
    return METRICS.get(key) or EXTRA_LABELS.get(key) or (key, "number")


def baseline_file(settings) -> Path:
    """The v1 baseline run with the same integrations setting as this one."""
    name = "compose-defaults" if settings.mcp_servers else "integrations-off"
    return settings.evaluation_dir / "baseline-v1" / f"{name}.json"


def results_dir(settings) -> Path:
    return settings.evaluation_dir / "results"


def run_mode(run: dict[str, Any]) -> str:
    """Runs from before IIAPP-7 have no agent mode: they were the single pipeline."""
    return run.get("agent_mode") or "single"


def read_run(path: Path) -> dict[str, Any] | None:
    """A saved run, or None if the file is missing or not a run."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("metrics"), dict) else None


def load_run(settings, run_id: str) -> dict[str, Any] | None:
    if not RUN_ID.fullmatch(run_id):
        return None
    return read_run(results_dir(settings) / f"{run_id}.json")


def list_runs(settings) -> list[dict[str, Any]]:
    """Every saved run, newest first."""
    folder = results_dir(settings)
    paths = sorted(folder.glob("*.json"), reverse=True) if folder.is_dir() else []
    runs = (read_run(p) for p in paths if RUN_ID.fullmatch(p.stem))
    return [run for run in runs if run is not None]


def comparison_rows(
    baseline: dict[str, Any] | None, columns: list[dict[str, Any] | None]
) -> list[dict[str, Any]]:
    """One row per metric of SECTIONS: label, kind, the baseline's value and each column's."""
    base = (baseline or {}).get("metrics", {})
    rows = []
    for section, keys in SECTIONS.items():
        for key in keys:
            label, kind = metric_label(key)
            rows.append(
                {
                    "section": section,
                    "key": key,
                    "label": label,
                    "kind": kind,
                    "baseline": base.get(key),
                    "values": [(run or {}).get("metrics", {}).get(key) for run in columns],
                }
            )
    return rows
