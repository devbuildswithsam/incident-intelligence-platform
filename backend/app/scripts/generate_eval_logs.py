"""Generate the log files of the evaluation scenarios (evaluation/scenarios/*/logs/).

    uv run python -m app.scripts.generate_eval_logs

Reads each scenario's incident.json, plants its failure (see
app/sample_logs/eval_scenarios.py) and writes the logs next to it. The logs
end 30 minutes after detection (they don't show the fix). Same seed,
same files: a test checks the committed files are up to date. Everything in
them is fictional.
"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from app.ai.evaluation.scenarios import read_incident, scenario_folders
from app.core.config import get_settings
from app.sample_logs.eval_scenarios import EVAL_SCENARIOS
from app.sample_logs.generator import DEFAULT_SEED, GeneratedLogs, generate_logs


def generate(root: Path, seed: int = DEFAULT_SEED) -> dict[Path, str]:
    """Every scenario's log files, in memory: path -> content."""
    folders = {read_incident(folder).external_ref: folder for folder in scenario_folders(root)}
    incidents = [read_incident(folder) for folder in folders.values()]
    result: GeneratedLogs = generate_logs(
        incidents, EVAL_SCENARIOS, seed, stop_after_detection=True
    )
    files = {}
    for relative, content in result.files.items():
        ref, name = relative.split("/", 1)
        files[folders[ref] / "logs" / name] = content
    return files


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.generate_eval_logs",
        description="Write the log files of the evaluation scenarios (deterministic).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=get_settings().evaluation_dir / "scenarios",
        help="scenarios folder (default: evaluation/scenarios)",
    )
    args = parser.parse_args(argv)

    files = generate(args.root)
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    lines = sum(content.count("\n") for content in files.values())
    print(f"Wrote {len(files)} log files ({lines} lines) under {args.root}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
