"""Load the synthetic sample incidents into the configured database.

    uv run python -m app.scripts.seed                 # sample_data/incidents/incidents.json
    uv run python -m app.scripts.seed --file my.json  # another file, same format

Safe to run again: existing INC- codes are skipped. Run migrations first
(`uv run alembic upgrade head`).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.services.sample_data_service import SampleDataService, load_sample_file


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.seed",
        description="Load the synthetic sample incidents (idempotent).",
    )
    parser.add_argument("--file", type=Path, help="sample incidents file (JSON)")
    parser.add_argument(
        "--allow-production",
        action="store_true",
        help="allow seeding when APP_ENV=production (normally refused)",
    )
    args = parser.parse_args(argv)
    settings = get_settings()

    if settings.app_env == "production" and not args.allow_production:
        print("Refusing to load sample data with APP_ENV=production (use --allow-production).")
        return 1

    path: Path = args.file or settings.sample_data_dir / "incidents" / "incidents.json"
    try:
        data = load_sample_file(path)
    except FileNotFoundError:
        print(f"Sample file not found: {path}")
        return 1
    except ValidationError as error:
        print(f"Invalid sample file {path}. Nothing was loaded.\n{error}")
        return 1

    with get_sessionmaker()() as session:
        result = SampleDataService(session).seed_incidents(data)

    print(
        f"Sample incidents from {path}: created {len(result.created)}, "
        f"skipped {len(result.skipped)} (already present)."
    )
    if result.resolved:
        print(
            f"Added the confirmed root cause and validated resolution of "
            f"{len(result.resolved)} past incident(s): {', '.join(result.resolved)}.\n"
            "Make them searchable as similar incidents with: "
            "python -m app.scripts.embed_incidents"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
