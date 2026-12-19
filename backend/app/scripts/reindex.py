"""Bring Qdrant back in line with Postgres, and fill it (IIAPP-3).

    uv run python -m app.scripts.reindex            # repair: only what is missing
    uv run python -m app.scripts.reindex --fresh    # drop the collections, embed everything

Run it once after upgrading to IIAPP-3 (migration 0032 moved the vectors out of
Postgres), after restoring a database backup, or if the Qdrant volume was lost.
Safe to run again: complete documents and incidents are skipped. Only redacted
text is embedded (the stored pages and incident profiles).
"""

import argparse
import sys
from collections.abc import Sequence

from app.ai.errors import LLMError
from app.db.session import get_sessionmaker
from app.repositories.vector_repository import VectorStoreUnavailable
from app.services.reindex_service import ReindexService


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.reindex",
        description="Make the Qdrant vectors match the chunks in Postgres (idempotent).",
    )
    parser.add_argument(
        "--fresh", action="store_true", help="drop the collections and embed everything again"
    )
    args = parser.parse_args(argv)
    with get_sessionmaker()() as session:
        try:
            results = ReindexService(session).run(fresh=args.fresh)
        except LLMError as error:
            print(f"The embedding provider failed: {error}. Fix it and run this again.")
            return 1
        except VectorStoreUnavailable as error:
            print(f"{error.message}. Is Qdrant running (QDRANT_URL)? Then run this again.")
            return 1
        for result in results:
            config = result.config
            print(
                f"Configuration {config.id} ({config.status}, {config.provider}/{config.model}): "
                f"documents embedded {result.documents.embedded}, complete "
                f"{result.documents.complete}; incidents embedded {result.incidents.embedded}, "
                f"unchanged {result.incidents.complete}; stray points deleted "
                f"{result.orphan_points}; chunks that had lost their vectors "
                f"{result.missing_points}."
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
