"""Keeping incidents searchable for "similar incidents" (OPS-41, ADR 0011 section 9).

Each incident is one row in `knowledge_chunks` (source_type "incident"): its
**profile** (app/evidence/incident_profile.py), a short redacted text built
from the title, system, description, top error templates, the confirmed root
cause and the validated resolution, plus that text's vector.

**When it is (re-)embedded.** The services that change those facts call
`queue_embed(incident_id)` after their commit:

- IncidentService (created; title, description, system or category changed;
  the incident window changed, which regroups the errors)
- LogParsingService (a parsed upload regroups the errors)
- RootCauseService (a cause became, or stopped being, confirmed)
- FeedbackService (the validated resolution was saved)

`queue_embed` adds one small background job, `embed_incident`, unless one is
already waiting for that incident (de-duplicated: ten quick edits give one
job). The job builds the profile from the **current** data, so it always
embeds the latest version. If the profile's hash equals the stored one, it
sends nothing to the provider. `embed_all` does the same for every incident
(the backfill script, `python -m app.scripts.embed_incidents`).

Like documents, incidents are embedded with the **current** configuration
(the settings' fingerprint). During a rebuild (OPS-43) they are embedded
into the still active configuration too, so the index that answers
"similar incidents" stays up to date until the re-embedding job switches.

Not audited, like error groups: the profile is derived data, rebuilt from
facts whose changes are already in the audit log. The job and its
`llm_calls` row record each embedding.
"""

import logging
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.ai.embeddings.sparse import encode_document
from app.ai.errors import LLMError
from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError
from app.evidence.incident_profile import (
    ErrorTemplateFact,
    IncidentProfile,
    IncidentProfileFacts,
    build_incident_profile,
)
from app.models.incident import Incident
from app.models.job import Job
from app.models.knowledge import EmbeddingConfig, KnowledgeChunk, KnowledgeSourceType
from app.preprocessing.redaction import Redactor
from app.repositories.error_group_repository import ErrorGroupRepository
from app.repositories.feedback_repository import FeedbackRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.job_repository import JobRepository
from app.repositories.knowledge_repository import KnowledgeRepository
from app.repositories.root_cause_repository import RootCauseRepository
from app.services.embedding_service import EMBEDDING_PURPOSE, EmbeddingService
from app.services.knowledge_index_service import KnowledgeIndexService
from app.services.llm_service import CallContext

logger = logging.getLogger(__name__)

JOB_TYPE = "embed_incident"
INCIDENT = KnowledgeSourceType.INCIDENT
PROFILE_GROUPS = 5  # top error groups (by rank) in a profile


@dataclass(frozen=True)
class IncidentEmbedOutcome:
    incident_id: int
    external_ref: str
    embedded: bool  # False: the stored profile was already up to date
    chars: int
    config: EmbeddingConfig


def incident_payload(incident: Incident, redactor: Redactor) -> dict[str, object]:
    """An incident's metadata on its Qdrant point, for filters (IIAPP-3). The service
    name is redacted like the profile; no title or description."""
    return {
        "incident_id": incident.id,
        "service": redactor.redact(incident.affected_system).text,
        "category": incident.category.value,
        "environment": incident.environment.value,
        "started_at": incident.started_at.isoformat() if incident.started_at else None,
    }


class IncidentIndexService:
    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.incidents = IncidentRepository(session)
        self.knowledge = KnowledgeRepository(session)
        self.index = KnowledgeIndexService(session, self.settings)

    # --- The profile -----------------------------------------------------------------

    def profile(self, incident: Incident, redactor: Redactor | None = None) -> IncidentProfile:
        """The incident's redacted profile, from its current data."""
        groups = ErrorGroupRepository(self.session).list_for_incident(incident.id, PROFILE_GROUPS)
        cause = RootCauseRepository(self.session).latest_confirmed([incident.id]).get(incident.id)
        resolution = FeedbackRepository(self.session).resolution_for_incident(incident.id)
        facts = IncidentProfileFacts(
            title=incident.title,
            affected_system=incident.affected_system,
            category=incident.category.value,
            description=incident.description or "",
            top_errors=[ErrorTemplateFact(group.template, group.service) for group in groups],
            root_cause_title=cause.title if cause else None,
            root_cause_description=cause.description if cause else None,
            resolution=resolution.text if resolution else None,
        )
        return build_incident_profile(facts, redactor or Redactor.from_settings(self.settings))

    def stored_chunk(self, config: EmbeddingConfig, incident_id: int) -> KnowledgeChunk | None:
        chunks = self.knowledge.chunks(config.id, INCIDENT, incident_id)
        return chunks[0] if chunks else None

    # --- Queueing (called by the services that change incidents) ----------------------

    def queue_embed(self, incident_id: int) -> Job | None:
        """Queue an `embed_incident` job for this incident, unless one is waiting already.

        Call it after your own commit (it commits; with JOB_EXECUTION=inline the
        job runs at once). Does nothing when SIMILAR_INCIDENTS_AUTO_EMBED is off.
        """
        if not self.settings.similar_incidents_auto_embed:
            return None
        waiting = JobRepository(self.session).queued_for_incident(JOB_TYPE, incident_id)
        if waiting is not None:
            return waiting
        # Imported here: the job system imports this service (circular otherwise).
        from app.services.job_service import JobService

        return JobService(self.session).enqueue(
            JOB_TYPE, {"incident_id": incident_id}, incident_id=incident_id
        )

    # --- Embedding ---------------------------------------------------------------------

    def embed_incident(
        self, incident_id: int, *, job_id: int | None = None
    ) -> IncidentEmbedOutcome:
        """Store the incident's profile and its vector in the current configuration
        and, during a rebuild, in the still active one too (OPS-43), unless the
        stored one has the same hash. Flushes; the caller commits.

        Returns the outcome for the current configuration. Raises the provider's
        LLMError if embedding fails for it; a failure for the old active
        configuration is only logged (the new index has the profile, and the
        re-embedding job's final check adds it again if needed)."""
        incident = self._incident(incident_id)
        profile = self.profile(incident)
        configs = self.index.index_configs()  # the current one first
        outcome = self._store(incident, profile, configs[0], job_id)
        for other in configs[1:]:
            try:
                self._store(incident, profile, other, job_id)
            except (LLMError, ValueError) as error:
                logger.warning(
                    "%s's profile not added to the old index (configuration %s): %s",
                    incident.external_ref,
                    other.id,
                    error,
                )
        return outcome

    def embed_into(
        self, incident_id: int, config: EmbeddingConfig, *, job_id: int | None = None
    ) -> IncidentEmbedOutcome:
        """The same for one given configuration only (the re-embedding job, OPS-43)."""
        incident = self._incident(incident_id)
        return self._store(incident, self.profile(incident), config, job_id)

    def _incident(self, incident_id: int) -> Incident:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        return incident

    def _store(
        self,
        incident: Incident,
        profile: IncidentProfile,
        config: EmbeddingConfig,
        job_id: int | None,
    ) -> IncidentEmbedOutcome:
        stored = self.stored_chunk(config, incident.id)
        outcome = IncidentEmbedOutcome(
            incident.id, incident.external_ref, False, len(profile.text), config
        )
        if (
            stored is not None
            and stored.content_hash == profile.content_hash
            and stored.embedded_at is not None
        ):
            return outcome

        embedder = self.index.provider_for(config)
        [vector] = EmbeddingService(self.session, embedder).embed(
            [profile.embedding_text], CallContext(EMBEDDING_PURPOSE, job_id=job_id)
        )
        self.knowledge.delete_chunks(config.id, INCIDENT, incident.id)
        row = KnowledgeChunk(
            embedding_config_id=config.id,
            source_type=INCIDENT,
            source_id=incident.id,
            chunk_index=0,
            section=None,
            page=None,
            char_start=0,
            char_end=len(profile.text),
            text=profile.text,
            content_hash=profile.content_hash,
        )
        self.knowledge.add_chunks([row])
        self.session.flush()  # the point's ID is the row's
        self.knowledge.store_vectors(
            config,
            [row],
            [vector],
            [encode_document(profile.embedding_text)],
            incident_payload(incident, Redactor.from_settings(self.settings)),
        )
        self.session.flush()
        return IncidentEmbedOutcome(
            incident.id, incident.external_ref, True, len(profile.text), config
        )

    def embed_all(self) -> tuple[int, int]:
        """Embed every incident whose profile changed (the backfill). Commits after
        each incident, so an interrupted run keeps its progress.
        Returns (embedded, unchanged)."""
        embedded = unchanged = 0
        for incident_id in self.incidents.all_ids():
            outcome = self.embed_incident(incident_id)
            self.session.commit()
            if outcome.embedded:
                embedded += 1
            else:
                unchanged += 1
        return embedded, unchanged
