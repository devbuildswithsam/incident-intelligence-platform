"""Similar past incidents and their validated resolutions (OPS-41, ADR 0011 section 9).

    SimilarIncidentService(session).similar(incident_id)

1. Build the incident's redacted profile from its current data (the same
   function the index uses, app/evidence/incident_profile.py).
2. Take the **active** embedding configuration (never mix configurations).
   If the incident's stored profile there is current (same hash), reuse its
   vector; otherwise embed the profile now with that configuration's embedder.
3. Ask Qdrant for the nearest incident profiles of that configuration (the
   same repository query as the knowledge search, limited to source type
   "incident"), leaving out the incident itself.
4. Drop those below SIMILAR_INCIDENTS_MIN_SCORE. There is **no keyword
   check** here, unlike knowledge questions: both sides are whole incident
   profiles, not a short question, so a score is less noisy, and two
   incidents with the same cause are often told in different words.
5. Rank by `score = similarity + SIMILAR_INCIDENTS_RESOLUTION_BOOST` for an
   incident with a validated resolution (+0 otherwise), so a past incident
   that says how it was fixed comes before an equally similar one that
   doesn't. Ties: higher similarity first, then the newer incident.

Each result has its `EV-INC-<number>` evidence ID, whether it has a
validated resolution (and a short, redacted summary of it), and its
confirmed root cause if any. Resolutions and causes come from the current
data, so an incident confirmed a minute ago already shows them.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy.orm import Session

from app.ai.embeddings import EmbeddingProvider
from app.ai.embeddings.sparse import encode_query
from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError
from app.evidence.ids import incident_evidence_id
from app.evidence.incident_profile import SUMMARY_CHARS, clip
from app.models.feedback import ValidatedResolution
from app.models.incident import Incident
from app.models.knowledge import EmbeddingConfig, KnowledgeSourceType
from app.models.root_cause import RootCause
from app.preprocessing.redaction import Redactor
from app.repositories.feedback_repository import FeedbackRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.knowledge_repository import KnowledgeRepository
from app.repositories.root_cause_repository import RootCauseRepository
from app.repositories.vector_repository import SearchQuery
from app.services.incident_index_service import IncidentIndexService
from app.services.knowledge_index_service import IndexUnavailable, KnowledgeIndexService
from app.services.knowledge_search_service import REBUILD_NOTE, REINDEXING
from app.services.llm_service import CallContext

QUERY_PURPOSE = "similar_incidents_query"  # llm_calls.purpose when the profile is embedded now
CANDIDATES_FACTOR = 4  # fetch more than top_k, so the boost can reorder them

NOT_INDEXED = (
    "No incident has been indexed for similarity search yet. Run "
    "`python -m app.scripts.embed_incidents` (or wait for the embed_incident jobs)."
)
NO_MATCHES = "No other incident is similar enough to this one."


class SimilarStatus(StrEnum):
    OK = "ok"
    NO_MATCHES = "no_matches"
    REINDEXING = "reindexing"


@dataclass(frozen=True)
class SimilarIncident:
    incident: Incident
    similarity: float  # cosine similarity of the two profiles
    boost: float  # the resolution boost it got (0 without a validated resolution)
    resolution: ValidatedResolution | None
    resolution_summary: str | None  # redacted, short
    root_cause: RootCause | None  # the confirmed one
    root_cause_title: str | None  # its title, redacted

    @property
    def score(self) -> float:
        return round(self.similarity + self.boost, 4)

    @property
    def evidence_id(self) -> str:
        return incident_evidence_id(self.incident.external_ref)


@dataclass
class SimilarOutcome:
    incident: Incident
    status: SimilarStatus
    message: str | None
    config: EmbeddingConfig | None
    top_k: int
    min_score: float
    resolution_boost: float
    profile: str  # the redacted text that was compared
    embedded_now: bool = False  # the profile was stale or missing: embedded for this request
    results: list[SimilarIncident] = field(default_factory=list)


class SimilarIncidentService:
    def __init__(
        self,
        session: Session,
        settings: Settings | None = None,
        embedder_for: Callable[[EmbeddingConfig], EmbeddingProvider] | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.incidents = IncidentRepository(session)
        self.knowledge = KnowledgeRepository(session)
        self.index = KnowledgeIndexService(session, self.settings)
        self.profiles = IncidentIndexService(session, self.settings)
        self.embedder_for = embedder_for or self.index.provider_for

    def similar(self, incident_id: int, top_k: int | None = None) -> SimilarOutcome:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        settings = self.settings
        profile = self.profiles.profile(incident)
        outcome = SimilarOutcome(
            incident=incident,
            status=SimilarStatus.NO_MATCHES,
            message=NOT_INDEXED,
            config=None,
            top_k=top_k or settings.similar_incidents_top_k,
            min_score=settings.similar_incidents_min_score,
            resolution_boost=settings.similar_incidents_resolution_boost,
            profile=profile.text,
        )
        config = self.knowledge.active_config()
        if config is None:
            return outcome
        outcome.config = config
        rebuilding = config.fingerprint != settings.embedding_fingerprint

        stored = self.profiles.stored_chunk(config, incident.id)
        vector = (
            self.knowledge.stored_vector(config, stored)  # its own point in Qdrant
            if stored is not None and stored.content_hash == profile.content_hash
            else None
        )
        if vector is None:
            try:
                # A profile is compared with profiles: embed it as a document, not a query.
                vector = self.index.embed_for_search(
                    config,
                    profile.embedding_text,
                    CallContext(QUERY_PURPOSE),
                    embedder_for=self.embedder_for,
                    as_query=False,
                    what="the incident's profile",
                )
            except IndexUnavailable:
                outcome.status, outcome.message = SimilarStatus.REINDEXING, REINDEXING
                return outcome
            outcome.embedded_now = True

        # One extra for the incident itself, then room for the boost to reorder.
        candidates = (outcome.top_k + 1) * CANDIDATES_FACTOR
        # Hybrid (IIAPP-4): by meaning (the profile's vector) and by its exact words
        # (service names, error codes), fused. Scores stay cosine similarities.
        found = self.knowledge.search(
            config,
            [SearchQuery(vector, encode_query(profile.embedding_text))],
            candidates,
            source_types=(KnowledgeSourceType.INCIDENT,),
            hybrid=settings.retrieval_mode == "hybrid",
            candidates=max(candidates, settings.retrieval_candidates),
        )
        scores = {
            chunk.source_id: score
            for chunk, score in found
            if chunk.source_id != incident.id and score >= outcome.min_score
        }
        others = self.incidents.get_many(scores)
        resolutions = FeedbackRepository(self.session).resolutions_for_incidents(others)
        causes = RootCauseRepository(self.session).latest_confirmed(others)
        redactor = Redactor.from_settings(settings)

        results = []
        for other_id, other in others.items():
            resolution = resolutions.get(other_id)
            results.append(
                SimilarIncident(
                    incident=other,
                    similarity=round(scores[other_id], 4),
                    boost=outcome.resolution_boost if resolution else 0.0,
                    resolution=resolution,
                    resolution_summary=(
                        clip(redactor.redact(resolution.text).text, SUMMARY_CHARS)
                        if resolution
                        else None
                    ),
                    root_cause=causes.get(other_id),
                    root_cause_title=(
                        redactor.redact(causes[other_id].title).text if other_id in causes else None
                    ),
                )
            )
        results.sort(key=lambda r: (r.score, r.similarity, r.incident.id), reverse=True)
        outcome.results = results[: outcome.top_k]

        if outcome.results:
            outcome.status = SimilarStatus.OK
            outcome.message = REBUILD_NOTE if rebuilding else None
        else:
            indexed = any(chunk.source_id != incident.id for chunk, _ in found)
            outcome.message = NO_MATCHES if indexed else NOT_INDEXED
        return outcome
