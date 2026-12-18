"""Generate the synthetic sample logs into sample_data/logs/.

    uv run python -m app.scripts.generate_logs                   # default seed
    uv run python -m app.scripts.generate_logs --seed 7 --out ../tmp-logs

Same seed, same files (byte for byte). The committed files in
sample_data/logs/ are generated with the default seed; a test checks they
are up to date. Everything in them is fictional.
"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from app.core.config import get_settings
from app.sample_logs.generator import DEFAULT_SEED, generate_logs, write_logs
from app.sample_logs.scenarios import SCENARIOS
from app.services.sample_data_service import load_sample_file


def main(argv: Sequence[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.generate_logs",
        description="Write synthetic log files for the sample incidents (deterministic).",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="random seed")
    parser.add_argument(
        "--out",
        type=Path,
        default=settings.sample_data_dir / "logs",
        help="output folder (default: sample_data/logs)",
    )
    args = parser.parse_args(argv)

    incidents = load_sample_file(settings.sample_data_dir / "incidents" / "incidents.json")
    result = generate_logs(incidents.incidents, SCENARIOS, seed=args.seed)
    write_logs(result, args.out)

    lines = sum(content.count("\n") for content in result.files.values())
    print(
        f"Wrote {len(result.files)} log files ({lines} lines) for "
        f"{len(incidents.incidents)} incidents to {args.out} (seed {args.seed})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
