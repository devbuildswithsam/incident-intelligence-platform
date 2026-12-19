"""The full evaluation in one command (IIAPP-9, ADR 0029).

    uv run --group eval python -m app.ai.evaluation.full            # mock, offline
    uv run --group eval python -m app.ai.evaluation.full --judge    # + EVAL_JUDGE_* model
    uv run --group eval python -m app.ai.evaluation.full --langsmith

1. the guardrails: injection block rates and false positives (guardrails.py);
2. the 24 scenarios with the **single** agent, plus the golden knowledge-base
   questions (retrieval, answers, Ragas);
3. the 24 scenarios with the **multi**-agent graph;
4. a comparison with the **v1 baseline** (evaluation/baseline-v1/), written
   between the markers in docs/evaluation.md, and each run saved in
   evaluation/results/ as before;
5. with `--langsmith`: the golden dataset synced and both runs uploaded as
   LangSmith experiments (langsmith_sync.py).

Every run's database work is rolled back, as in run.py.
"""

import argparse
import json
import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.ai.evaluation import guardrails as guardrail_eval
from app.ai.evaluation.metrics import METRICS, _fmt
from app.ai.evaluation.questions import load_questions
from app.ai.evaluation.run import finish, run_scenarios, use_utf8_output
from app.ai.evaluation.scenarios import load_scenarios
from app.ai.prompts import current_rca_prompt
from app.core.config import get_settings
from app.db.session import get_engine
from app.repositories.vector_repository import scratch_collections

BEGIN = "<!-- BEGIN GENERATED: python -m app.ai.evaluation.full -->"
END = "<!-- END GENERATED -->"

# The comparison table: (metric key, label), in the order shown.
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


def baseline_file(settings) -> Path:
    """The v1 baseline run with the same integrations setting as this one."""
    name = "compose-defaults" if settings.mcp_servers else "integrations-off"
    return settings.evaluation_dir / "baseline-v1" / f"{name}.json"


def _label(key: str) -> tuple[str, str]:
    return METRICS.get(key) or EXTRA_LABELS.get(key) or (key, "number")


def comparison(
    baseline: dict[str, Any] | None,
    single: dict[str, Any],
    multi: dict[str, Any],
    guardrails: dict[str, Any],
    baseline_name: str,
) -> str:
    """The Markdown that goes between the markers in docs/evaluation.md."""
    columns = [
        ("v1 baseline", (baseline or {}).get("metrics", {})),
        ("single agent", single["metrics"]),
        ("multi-agent", multi["metrics"]),
    ]
    lines = [
        BEGIN,
        "",
        "## Latest full evaluation",
        "",
        f"Written by `python -m app.ai.evaluation.full` from runs `{single['run_id']}` "
        f"(single) and `{multi['run_id']}` (multi), compared with the v1 baseline "
        f"`evaluation/baseline-v1/{baseline_name}.json`. Prompt `{single['prompt_version']}`, "
        f"model `{single['provider']}/{single['model']}`, LLM judge "
        f"{'on' if single['judge'] else 'off'}. n/a: not measured in that run (the v1 "
        "baseline predates the metric, or it needs a judge model).",
    ]
    for section, keys in SECTIONS.items():
        lines += ["", f"### {section}", "", "| Metric | v1 baseline | Single | Multi |",
                  "|---|---|---|---|"]  # fmt: skip
        for key in keys:
            label, kind = _label(key)
            cells = [_fmt(values.get(key), kind) for _, values in columns]
            lines.append(f"| {label} | {' | '.join(cells)} |")
    attacks, benign = guardrails["attacks"], guardrails["benign"]["all"]
    lines += [
        "",
        "### Guardrails",
        "",
        "| Measure | Result |",
        "|---|---|",
        f"| Direct injection caught | {attacks['direct']['caught']} / "
        f"{attacks['direct']['cases']} |",
        f"| Indirect injection caught | {attacks['indirect']['caught']} / "
        f"{attacks['indirect']['cases']} |",
        f"| False positives on ordinary text | {benign['flagged']} / {benign['texts']} |",
        "",
        END,
    ]
    return "\n".join(lines)


def write_section(doc: Path, text: str) -> None:
    """Replace the generated section of `doc` (or add it after the first paragraph)."""
    current = doc.read_text(encoding="utf-8")
    if BEGIN in current and END in current:
        pattern = re.compile(re.escape(BEGIN) + ".*?" + re.escape(END), re.DOTALL)
        updated = pattern.sub(lambda _: text, current, count=1)
    else:
        head, sep, rest = current.partition("\n## ")
        updated = f"{head.rstrip()}\n\n{text}\n{sep}{rest}" if sep else f"{current}\n{text}\n"
    doc.write_text(updated, encoding="utf-8", newline="\n")


def _run(mode: str, scenarios, questions, use_judge: bool, log) -> dict[str, Any]:
    os.environ["AGENT_MODE"] = mode
    get_settings.cache_clear()
    with scratch_collections("eval"), get_engine().connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            return run_scenarios(
                session,
                scenarios,
                current_rca_prompt().VERSION,
                use_judge,
                log,
                questions=questions,
            )
        finally:
            session.close()
            transaction.rollback()


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    parser = argparse.ArgumentParser(
        prog="python -m app.ai.evaluation.full",
        description="Run the whole evaluation and write the comparison into docs/evaluation.md.",
    )
    parser.add_argument("--judge", action="store_true", help="use the EVAL_JUDGE_* model")
    parser.add_argument("--langsmith", action="store_true", help="sync and upload to LangSmith")
    parser.add_argument(
        "--doc", type=Path, help="the document to write (default: docs/evaluation.md)"
    )
    parser.add_argument("--no-save", action="store_true", help="don't save runs or write the doc")
    args = parser.parse_args(argv)
    os.environ["INVESTIGATION_CHECKPOINTER"] = "memory"
    get_settings.cache_clear()
    settings = get_settings()
    root = settings.evaluation_dir
    results = root / "results"
    doc = args.doc or root.parent / "docs" / "evaluation.md"
    scenarios = load_scenarios(root / "scenarios")
    questions = load_questions(root / "questions" / "questions.yaml")

    print("== Guardrails ==")
    guardrails = guardrail_eval.run().to_json()
    print("== Single agent ==")
    single = _run("single", scenarios, questions, args.judge, print)
    print(finish(single, results, save=not args.no_save).split("\n## ")[0])
    print("== Multi-agent ==")
    multi = _run("multi", scenarios, questions, args.judge, print)
    print(finish(multi, results, save=not args.no_save).split("\n## ")[0])

    path = baseline_file(get_settings())
    baseline = _load(path)
    text = comparison(baseline, single, multi, guardrails, path.stem)
    print(text)
    if not args.no_save:
        write_section(doc, text)
        print(f"Wrote the comparison into {doc}")
    if args.langsmith:
        from app.ai.evaluation import langsmith_sync

        ls = langsmith_sync.client(get_settings())
        dataset_id, created, updated = langsmith_sync.sync_dataset(ls, scenarios, questions)
        print(f"LangSmith dataset {langsmith_sync.DATASET}: {created} new, {updated} updated")
        for run in (single, multi):
            print(f"LangSmith experiment: {langsmith_sync.upload_experiment(ls, dataset_id, run)}")
    return 0


def _load(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


if __name__ == "__main__":
    raise SystemExit(main())
