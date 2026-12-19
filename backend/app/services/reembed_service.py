"""Re-embedding: rebuild the knowledge index when the embedding settings change (OPS-43).

ADR 0011, section 7. Changing any embedding or chunking setting (provider,
model, model version, dimension, chunk size, overlap) gives a new
**fingerprint**, so a new `embedding_configs` row, which starts as
"building". Searches keep using the **active** configuration (with its own
embedder) until this service has rebuilt the new one completely:

    status()   is a rebuild needed? (the settings' fingerprint vs the active one)
    start()    queue one "reembed" job for the settings' configuration
    the job    prepare → documents → incidents → switch (app/jobs/types/reembed.py)
    cleanup()  afterwards: delete the retired configurations' rows and indexes

**No gap, two guarantees.**

1. *Dual writes.* While a rebuild is pending, new or changed content (a
   document upload, an incident's profile) is written to both the new and
   the active configuration (`KnowledgeIndexService.index_configs`), so the
   index that answers searches doesn't miss it.
2. *A final check before the switch.* The "switch" step compares the two
   indexes: every document and incident the active index can find must be
   complete in the new one. Anything missing (say, added by a process that
   still had the old settings) is embedded first. Then, in **one
   transaction** with both configuration rows locked, the check runs again
   and the new configuration becomes "active" and the old one "retired".
   A search sees either the old complete index or the new complete one.

**Resumable.** Documents and incidents already complete in the new
configuration are skipped, and each one is committed as soon as it's done,
so a failed job (provider down) retried later continues where it stopped.

Documents are re-chunked from their stored, already redacted pages
(`document_pages`), never from the raw files, with the new configuration's
chunk sizes. Incident profiles are rebuilt from the current data
(app/evidence/incident_profile.py).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.core.permissions import Permission
from app.models.job import Job, JobStatus
from app.models.knowledge import EmbeddingConfig, EmbeddingConfigStatus, KnowledgeSourceType
from app.repositories.document_repository import DocumentRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.job_repository import JobRepository
from app.repositories.knowledge_repository import KnowledgeRepository
from app.services.audit_service import AuditService
from app.services.authorization import authorize
from app.services.incident_index_service import IncidentIndexService
from app.services.knowledge_index_service import CONFIG_ENTITY, KnowledgeIndexService

logger = logging.getLogger(__name__)

JOB_TYPE = "reembed"
DOCUMENT = KnowledgeSourceType.DOCUMENT
INCIDENT = KnowledgeSourceType.INCIDENT
# How often the switch step catches up with content that arrived meanwhile
# before it gives up (the job fails and can be retried).
MAX_SWITCH_ROUNDS = 3
START_COMMAND = "uv run python -m app.scripts.reembed --start"

# (done, total, embedded now, already complete) after each item.
ItemProgress = Callable[[int, int, int, int], None]


@dataclass
class IndexStatus:
    """Is the index built with the configured settings? (status endpoint and CLI)"""

    settings_fingerprint: str
    rebuild_needed: bool
    message: str
    active: EmbeddingConfig | None
    target: EmbeddingConfig | None  # the settings' configuration, if registered and not active
    configs: list[EmbeddingConfig]
    chunk_counts: dict[int, tuple[int, int]]  # {config id: (chunks, embedded)}
    job: Job | None  # the latest reembed job


@dataclass(frozen=True)
class RebuildCounts:
    total: int
    embedded: int  # embedded now
    complete: int  # already complete in the new configuration: skipped


@dataclass(frozen=True)
class CleanedUp:
    config: EmbeddingConfig
    deleted_chunks: int
    dropped_collection: str


@dataclass
class Missing:
    """What the active index can find but the new one can't yet."""

    documents: list[int] = field(default_factory=list)
    incidents: list[int] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.documents or self.incidents)


class ReembedService:
    def __init__(
        self,
        session: Session,
        settings: Settings | None = None,
        audit: AuditService | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.audit = audit or AuditService(session)
        self.knowledge = KnowledgeRepository(session)
        self.index = KnowledgeIndexService(session, self.settings, self.audit)
        self.documents = DocumentRepository(session)
        self.incidents = IncidentRepository(session)
        self.jobs = JobRepository(session)

    # --- Detection ---------------------------------------------------------------------

    def status(self) -> IndexStatus:
        """Compare the settings' fingerprint with the active configuration. Read-only:
        a new configuration is only registered by start() (or by new content)."""
        fingerprint = self.settings.embedding_fingerprint
        active = self.knowledge.active_config()
        current = self.index.find_current_config()
        job = self.jobs.latest_of_type(JOB_TYPE)
        rebuild_needed = active is not None and active.fingerprint != fingerprint
        target = current if current is not None and current is not active else None
        if active is None:
            message = "Nothing is indexed yet: the first configuration becomes active at once."
        elif not rebuild_needed:
            message = (
                f"Up to date: the active index (configuration {active.id}) uses the "
                "configured embedding settings."
            )
        else:
            new = (
                f"configuration {current.id} ({current.status})"
                if current is not None
                else "a configuration that isn't registered yet"
            )
            message = (
                f"The embedding settings changed: they point to {new}, but searches use "
                f"configuration {active.id} ({active.provider}/{active.model}, "
                f"{active.dimension} dimensions, {active.chunking_version})."
            )
            if job is not None and job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                message += f" Re-embedding job {job.id} is {job.status}."
            else:
                message += f" Rebuild the index: {START_COMMAND}"
        return IndexStatus(
            settings_fingerprint=fingerprint,
            rebuild_needed=rebuild_needed,
            message=message,
            active=active,
            target=target,
            configs=self.knowledge.configs(),
            chunk_counts=self.knowledge.config_chunk_counts(),
            job=job,
        )

    # --- Starting the job --------------------------------------------------------------

    def start(self, *, claim: bool = False) -> tuple[Job, bool]:
        """Queue a "reembed" job for the settings' configuration (registering it).

        Only one runs at a time: a queued or running one is returned instead.
        Refused (409) when the active index already uses the settings. With
        `claim=True` the job is stored as running for the caller to run itself
        (the CLI), so a worker doesn't take it too. Returns (job, created now?).
        """
        authorize(self.session, Permission.KNOWLEDGE_MANAGE, "rebuild the knowledge index")
        # Imported here: the job system imports this module (circular otherwise).
        from app.services.job_service import JobService

        target = self.index.current_config()
        self.session.commit()  # the registration stays, whatever happens next
        if target.status == EmbeddingConfigStatus.ACTIVE:
            raise RequestRejected(
                409,
                f"Nothing to rebuild: the active index (configuration {target.id}) already "
                "uses the configured embedding settings.",
            )
        unfinished = self.jobs.latest_of_type(JOB_TYPE, (JobStatus.QUEUED, JobStatus.RUNNING))
        if unfinished is not None:
            return unfinished, False
        job = JobService(self.session).enqueue(
            JOB_TYPE, {"embedding_config_id": target.id}, claim=claim
        )
        return job, True

    # --- The job's steps (app/jobs/types/reembed.py) -----------------------------------

    def config(self, config_id: int) -> EmbeddingConfig:
        config = self.session.get(EmbeddingConfig, config_id)
        if config is None:
            raise NotFoundError("Embedding configuration", config_id)
        return config

    def prepare(self, config_id: int, *, job_id: int | None = None) -> EmbeddingConfig:
        """Get the target ready to be built. Flushes; the caller commits.

        - A **retired** target (the settings went back to an older configuration)
          becomes "building" again, and its old rows are deleted: they may be
          out of date, so it is rebuilt from scratch.
        - Its Qdrant collection is created if missing (a cleanup may have dropped it).
        - Other "building" configurations are retired: the settings moved on
          from them, and nothing would ever finish them.
        """
        target = self.config(config_id)
        if target.status == EmbeddingConfigStatus.ACTIVE:
            return target  # nothing to do; the later steps say so
        if target.status == EmbeddingConfigStatus.RETIRED:
            deleted = self.knowledge.delete_config_chunks(target.id)
            target.status = EmbeddingConfigStatus.BUILDING
            target.retired_at = None
            self._audit(
                target,
                "embedding_config.revived",
                EmbeddingConfigStatus.RETIRED,
                job_id,
                f"The settings point to this retired configuration again: rebuilding it "
                f"from scratch ({deleted} old chunks deleted).",
            )
        self.knowledge.create_collection(target)
        now = datetime.now(UTC)
        for other in self.knowledge.configs_with_status(EmbeddingConfigStatus.BUILDING):
            if other.id == target.id:
                continue
            other.status = EmbeddingConfigStatus.RETIRED
            other.retired_at = now
            self._audit(
                other,
                "embedding_config.abandoned",
                EmbeddingConfigStatus.BUILDING,
                job_id,
                f"Never finished: the settings now point to configuration {target.id}.",
            )
        self._audit(
            target,
            "embedding_config.rebuild_started",
            target.status,
            job_id,
            "Re-embedding every document and incident with this configuration.",
        )
        self.session.flush()
        return target

    def rebuild_documents(
        self,
        target: EmbeddingConfig,
        *,
        job_id: int | None = None,
        on_item: ItemProgress | None = None,
    ) -> RebuildCounts:
        """Chunk and embed every ready document into `target`, skipping complete ones.
        Commits after each document. Raises the provider's LLMError."""
        ids = self.documents.ready_ids()
        indexed = self.knowledge.indexed_sources(target.id, DOCUMENT)
        embedded = complete = 0
        for position, document_id in enumerate(ids, start=1):
            if indexed.get(document_id):
                complete += 1
            else:
                self._rebuild_document(
                    document_id, target, fresh=document_id not in indexed, job_id=job_id
                )
                self.session.commit()
                embedded += 1
            if on_item is not None:
                on_item(position, len(ids), embedded, complete)
        return RebuildCounts(len(ids), embedded, complete)

    def rebuild_incidents(
        self,
        target: EmbeddingConfig,
        *,
        job_id: int | None = None,
        on_item: ItemProgress | None = None,
    ) -> RebuildCounts:
        """Embed every incident's current profile into `target`; an unchanged, already
        embedded profile is skipped. Commits after each incident."""
        ids = self.incidents.all_ids()
        profiles = IncidentIndexService(self.session, self.settings)
        embedded = complete = 0
        for position, incident_id in enumerate(ids, start=1):
            outcome = profiles.embed_into(incident_id, target, job_id=job_id)
            self.session.commit()
            if outcome.embedded:
                embedded += 1
            else:
                complete += 1
            if on_item is not None:
                on_item(position, len(ids), embedded, complete)
        return RebuildCounts(len(ids), embedded, complete)

    def missing(self, target: EmbeddingConfig) -> Missing:
        """Documents and incidents not complete in `target` although the active index
        has them (or `target` has only some of their chunks)."""
        active = self.knowledge.active_config()
        missing = Missing()
        for source_type, ids, out in (
            (DOCUMENT, self.documents.ready_ids(), missing.documents),
            (INCIDENT, self.incidents.all_ids(), missing.incidents),
        ):
            new = self.knowledge.indexed_sources(target.id, source_type)
            old = (
                self.knowledge.indexed_sources(active.id, source_type)
                if active is not None and active.id != target.id
                else {}
            )
            out.extend(i for i in ids if (i in old or i in new) and not new.get(i))
        return missing

    def switch(
        self, config_id: int, *, job_id: int | None = None
    ) -> tuple[EmbeddingConfig, EmbeddingConfig | None]:
        """Make `target` the active configuration, once it is complete. Commits.

        Catches up first with anything still missing (see the module docstring),
        then switches in one transaction with both rows locked. Returns
        (target, the configuration it replaced). Raises RuntimeError if content
        kept arriving faster than it could be caught up (retry the job).
        """
        for _ in range(MAX_SWITCH_ROUNDS):
            target = self.config(config_id)
            if target.status == EmbeddingConfigStatus.ACTIVE:
                return target, None
            pending = self.missing(target)
            if pending:
                self._catch_up(target, pending, job_id)
                continue

            # The switch itself: lock both rows, check again, flip both statuses.
            active = self.knowledge.active_config()
            ids = [config_id] + ([active.id] if active is not None else [])
            self.knowledge.lock_configs(ids)
            target = self.config(config_id)
            if target.status != EmbeddingConfigStatus.BUILDING:
                self.session.rollback()
                raise RuntimeError(
                    f"Configuration {config_id} is {target.status} now, not building: "
                    "start a new re-embedding job."
                )
            if self.knowledge.active_config() != active or self.missing(target):
                self.session.rollback()  # something changed meanwhile: go round again
                continue
            now = datetime.now(UTC)
            if active is not None:
                active.status = EmbeddingConfigStatus.RETIRED
                active.retired_at = now
                self.session.flush()  # never two active rows, even inside the transaction
                self._audit(
                    active,
                    "embedding_config.retired",
                    EmbeddingConfigStatus.ACTIVE,
                    job_id,
                    f"Replaced by configuration {target.id}. Its vectors stay until the "
                    "cleanup (python -m app.scripts.reembed --cleanup).",
                )
            target.status = EmbeddingConfigStatus.ACTIVE
            target.activated_at = now
            self._audit(
                target,
                "embedding_config.activated",
                EmbeddingConfigStatus.BUILDING,
                job_id,
                "Re-embedding complete: searches use this configuration now"
                + (f" instead of configuration {active.id}." if active is not None else "."),
            )
            self.session.commit()
            logger.info("Embedding configuration %s is active now", target.id)
            return target, active
        raise RuntimeError(
            "New content kept arriving while switching; nothing was switched. Retry the job."
        )

    # --- Cleanup -----------------------------------------------------------------------

    def cleanup(self, config_id: int | None = None) -> list[CleanedUp]:
        """Delete the chunks and drop the Qdrant collection of retired configurations (all of
        them, or one). The configuration rows stay, for the audit trail. Commits.

        Refused (409) for an active or building configuration: never delete the
        index that answers searches, or one that is being built.
        """
        if config_id is not None:
            config = self.config(config_id)
            if config.status != EmbeddingConfigStatus.RETIRED:
                raise RequestRejected(
                    409,
                    f"Configuration {config.id} is {config.status}: only retired "
                    "configurations can be cleaned up.",
                )
            configs = [config]
        else:
            configs = self.knowledge.configs_with_status(EmbeddingConfigStatus.RETIRED)
        cleaned: list[CleanedUp] = []
        for config in configs:
            collection = self.knowledge.vectors.collection_name(config)
            had_collection = self.knowledge.collection_exists(config)
            deleted = self.knowledge.delete_config_chunks(config.id)  # drops the collection
            if deleted == 0 and not had_collection:
                continue  # cleaned up before
            self.knowledge.drop_collection(config)  # in case it had no chunks left
            self.audit.record(
                action="embedding_config.cleaned_up",
                entity_type=CONFIG_ENTITY,
                entity_id=config.id,
                before={"chunks": deleted, "vector_collection": collection},
                after={"chunks": 0, "vector_collection": None},
                note="The retired configuration's chunks and Qdrant collection were dropped.",
            )
            cleaned.append(CleanedUp(config, deleted, collection))
        self.session.commit()
        return cleaned

    # --- Helpers -----------------------------------------------------------------------

    def _rebuild_document(
        self, document_id: int, target: EmbeddingConfig, *, fresh: bool, job_id: int | None
    ) -> None:
        """(Re-)chunk one document from its redacted pages if needed, then embed the
        chunks without a vector. `fresh=False` keeps the chunks a failed attempt
        already made and embeds only what's missing."""
        document = self.documents.get(document_id)
        if document is None:  # deleted meanwhile
            return
        if fresh:
            pages = self.documents.pages(document_id)
            self.index.chunk_document_for(document, pages, target)
        self.index.embed_document(document, target, job_id=job_id)

    def _catch_up(self, target: EmbeddingConfig, pending: Missing, job_id: int | None) -> None:
        indexed = self.knowledge.indexed_sources(target.id, DOCUMENT)
        for document_id in pending.documents:
            self._rebuild_document(
                document_id, target, fresh=document_id not in indexed, job_id=job_id
            )
            self.session.commit()
        profiles = IncidentIndexService(self.session, self.settings)
        for incident_id in pending.incidents:
            profiles.embed_into(incident_id, target, job_id=job_id)
            self.session.commit()
        logger.info(
            "Caught up before the switch: %s documents, %s incidents",
            len(pending.documents),
            len(pending.incidents),
        )

    def _audit(
        self,
        config: EmbeddingConfig,
        action: str,
        before: EmbeddingConfigStatus,
        job_id: int | None,
        note: str,
    ) -> None:
        self.audit.record(
            action=action,
            entity_type=CONFIG_ENTITY,
            entity_id=config.id,
            before={"status": before.value},
            after={
                "status": config.status.value,
                "fingerprint": config.fingerprint,
                "job_id": job_id,
            },
            note=note,
        )


def log_index_status(session: Session, settings: Settings | None = None) -> IndexStatus | None:
    """Log whether the index matches the embedding settings (API and worker start).
    Never raises: a database that isn't up yet only gives a warning."""
    try:
        status = ReembedService(session, settings).status()
    except Exception as error:  # startup must not fail because of this check
        logger.warning("Could not check the embedding configuration: %s", error)
        return None
    finally:
        session.rollback()
    if status.rebuild_needed:
        logger.warning("Knowledge index: %s", status.message)
    else:
        logger.info("Knowledge index: %s", status.message)
    return status
