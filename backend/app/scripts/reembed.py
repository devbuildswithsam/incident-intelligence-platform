"""Check and rebuild the knowledge index after the embedding settings changed (OPS-43).

    uv run python -m app.scripts.reembed                  # status: is a rebuild needed?
    uv run python -m app.scripts.reembed --start          # rebuild now, in this process
    uv run python -m app.scripts.reembed --start --queue  # only queue it for the worker
    uv run python -m app.scripts.reembed --cleanup        # drop retired configurations' vectors
    uv run python -m app.scripts.reembed --cleanup --config-id 3

Change EMBEDDING_* or CHUNK_* in .env, run `--start`, and the index is
rebuilt with the new settings while searches keep using the old one; the
switch happens only when the new index is complete. `--cleanup` then deletes
the old chunks and their Qdrant collection (never the active configuration's).
See ADR 0011, section 7, and app/services/reembed_service.py.
"""

import argparse
import sys
from collections.abc import Sequence

from app.core.errors import NotFoundError, RequestRejected
from app.db.session import get_sessionmaker
from app.jobs.runner import run_job
from app.models.job import Job, JobStatus
from app.models.knowledge import EmbeddingConfig
from app.services.reembed_service import IndexStatus, ReembedService


def _describe(config: EmbeddingConfig, counts: dict[int, tuple[int, int]]) -> str:
    chunks, embedded = counts.get(config.id, (0, 0))
    return (
        f"  {config.id:>3}  {config.status:<8}  {config.provider}/{config.model} "
        f"v{config.model_version or '-'}, {config.dimension} dims, {config.chunking_version}"
        f"  ({embedded:,}/{chunks:,} chunks embedded)"
    )


def print_status(status: IndexStatus) -> None:
    print(status.message)
    print(f"Settings fingerprint: {status.settings_fingerprint}")
    if status.configs:
        print("Configurations:")
        for config in status.configs:
            print(_describe(config, status.chunk_counts))
    if status.job is not None:
        print(f"Latest re-embedding job: {status.job.id} ({status.job.status})")


def print_job(job: Job) -> None:
    print(f"Job {job.id} ({job.type}): {job.status}" + (f" - {job.error}" if job.error else ""))
    for step in job.steps:
        print(f"  {step.position}. {step.name:<10} {step.status:<9} {step.message or ''}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.reembed",
        description="Check or rebuild the knowledge index for the current embedding settings.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--start", action="store_true", help="rebuild the index now")
    action.add_argument(
        "--cleanup", action="store_true", help="drop the vectors of retired configurations"
    )
    parser.add_argument(
        "--queue", action="store_true", help="with --start: only queue the job for the worker"
    )
    parser.add_argument("--config-id", type=int, help="with --cleanup: only this configuration")
    args = parser.parse_args(argv)

    with get_sessionmaker()() as session:
        service = ReembedService(session)
        if args.cleanup:
            try:
                cleaned = service.cleanup(args.config_id)
            except (RequestRejected, NotFoundError) as error:
                print(f"Refused: {error.message}")
                return 1
            if not cleaned:
                print("Nothing to clean up: no retired configuration has vectors left.")
            for item in cleaned:
                print(
                    f"Configuration {item.config.id}: deleted {item.deleted_chunks:,} chunks "
                    f"and dropped {item.dropped_collection}."
                )
            return 0

        if not args.start:
            print_status(service.status())
            return 0

        try:
            job, created = service.start(claim=not args.queue)
        except RequestRejected as error:
            print(error.message)
            return 0
        if job.status == JobStatus.QUEUED:
            print(f"Re-embedding job {job.id} is queued: the worker runs it.")
            print(f"  Progress: GET http://localhost:8000/api/jobs/{job.id}")
            return 0
        if created:
            print(
                f"Running re-embedding job {job.id} here. Searches use the old index until it ends."
            )
            job = run_job(session, job)
        else:
            print(f"Re-embedding job {job.id} is already {job.status}.")
        print_job(job)
        if job.status == JobStatus.FAILED:
            print("Fix the cause, then run --start again: finished work is skipped.")
            return 1
        print_status(service.status())
    return 0


if __name__ == "__main__":
    sys.exit(main())
