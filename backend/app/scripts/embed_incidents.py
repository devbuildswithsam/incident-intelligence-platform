"""Embed every incident's profile for similar-incidents search (OPS-41, the backfill).

    uv run python -m app.scripts.embed_incidents

Builds each incident's redacted profile (title, system, description, top
error templates, confirmed root cause, validated resolution) and embeds it
with the current embedding settings. Safe to run again: an incident whose
profile hasn't changed is skipped without calling the embedding provider.
New changes are picked up by `embed_incident` jobs, so this is only needed
once for incidents created before OPS-41 (and after seeding).
"""

import argparse
import sys
from collections.abc import Sequence

from app.ai.providers import LLMError
from app.db.session import get_sessionmaker
from app.services.incident_index_service import IncidentIndexService


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.embed_incidents",
        description="Embed every incident's profile for similar-incidents search (idempotent).",
    )
    parser.parse_args(argv)
    with get_sessionmaker()() as session:
        service = IncidentIndexService(session)
        try:
            embedded, unchanged = service.embed_all()
        except LLMError as error:
            print(f"The embedding provider failed: {error}. Fix it and run this again.")
            return 1
        config = service.index.current_config()
    print(
        f"Incident profiles: embedded {embedded}, unchanged {unchanged} "
        f"(configuration {config.id}: {config.provider}/{config.model}, "
        f"{config.dimension} dimensions)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
