"""Job type "reembed": rebuild the knowledge index with new embedding settings (OPS-43).

Payload: {"embedding_config_id": 7} (the configuration to build). Steps:

    prepare    get the configuration ready (revive it if it was retired, make
               sure its Qdrant collection exists, retire abandoned "building" ones)
    documents  re-chunk every ready document from its redacted pages and embed
               it with the new configuration ("3 of 4 documents")
    incidents  embed every incident's profile with it ("12 of 15 incidents")
    switch     embed anything added meanwhile that is still missing, then make
               it the active configuration and retire the old one, in one
               transaction

Searches keep using the old active configuration until "switch". Safe to
retry: complete documents and unchanged incidents are skipped. Queued by
`python -m app.scripts.reembed --start` or POST /api/knowledge/reembed. All
the logic is in ReembedService (app/services/reembed_service.py).
"""

from app.jobs.registry import JobContext, JobStepDef, JobType, register
from app.models.knowledge import EmbeddingConfig, EmbeddingConfigStatus
from app.services.reembed_service import JOB_TYPE, ItemProgress, RebuildCounts, ReembedService

NAME = JOB_TYPE
ALREADY_ACTIVE = "already_active"


def _service(context: JobContext) -> ReembedService:
    return ReembedService(context.session)


def _target(context: JobContext) -> EmbeddingConfig:
    return _service(context).config(int(context.payload["embedding_config_id"]))


def _plural(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def _progress(context: JobContext, word: str) -> ItemProgress:
    def show(done: int, total: int, embedded: int, complete: int) -> None:
        context.progress(
            f"{done:,} of {_plural(total, word)} ({embedded:,} embedded, "
            f"{complete:,} already done)…"
        )

    return show


def _summary(counts: RebuildCounts, word: str, config: EmbeddingConfig) -> str:
    return (
        f"{counts.total:,} of {_plural(counts.total, word)} in configuration {config.id}: "
        f"{counts.embedded:,} embedded now, {counts.complete:,} already done."
    )


def prepare(context: JobContext) -> str:
    service = _service(context)
    target = service.prepare(int(context.payload["embedding_config_id"]), job_id=context.job.id)
    if target.status == EmbeddingConfigStatus.ACTIVE:
        context.state[ALREADY_ACTIVE] = True
        return f"Configuration {target.id} is already active: nothing to rebuild."
    context.state["documents_total"] = len(service.documents.ready_ids())
    context.state["incidents_total"] = len(service.incidents.all_ids())
    return (
        f"Building configuration {target.id} ({target.provider}/{target.model}, "
        f"{target.dimension} dimensions, chunks {target.chunking_version}): "
        f"{_plural(context.state['documents_total'], 'document')} and "
        f"{_plural(context.state['incidents_total'], 'incident')} to index."
    )


def documents(context: JobContext) -> str:
    if context.state.get(ALREADY_ACTIVE):
        return "Skipped: already active."
    target = _target(context)
    counts = _service(context).rebuild_documents(
        target, job_id=context.job.id, on_item=_progress(context, "document")
    )
    context.state["documents"] = {"total": counts.total, "embedded": counts.embedded}
    return _summary(counts, "document", target)


def incidents(context: JobContext) -> str:
    if context.state.get(ALREADY_ACTIVE):
        return "Skipped: already active."
    target = _target(context)
    counts = _service(context).rebuild_incidents(
        target, job_id=context.job.id, on_item=_progress(context, "incident")
    )
    context.state["incidents"] = {"total": counts.total, "embedded": counts.embedded}
    return _summary(counts, "incident", target)


def switch(context: JobContext) -> str:
    if context.state.get(ALREADY_ACTIVE):
        return "Skipped: already active."
    context.progress("Checking that the new index is complete, then switching…")
    target, old = _service(context).switch(
        int(context.payload["embedding_config_id"]), job_id=context.job.id
    )
    context.state["switched"] = True
    if old is None:
        return f"Configuration {target.id} is active now."
    return (
        f"Configuration {target.id} is active now; configuration {old.id} is retired. "
        "Drop its vectors with: python -m app.scripts.reembed --cleanup"
    )


STEPS: tuple[JobStepDef, ...] = (
    JobStepDef("prepare", prepare),
    JobStepDef("documents", documents),
    JobStepDef("incidents", incidents),
    JobStepDef("switch", switch),
)

register(JobType(NAME, STEPS))
