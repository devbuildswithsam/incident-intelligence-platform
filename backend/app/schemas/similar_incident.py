"""API shapes for similar incidents (OPS-41)."""

from datetime import datetime

from pydantic import BaseModel

from app.models.incident import IncidentStatus
from app.schemas.document import EmbeddingConfigRead
from app.services.similar_incident_service import SimilarIncident, SimilarOutcome, SimilarStatus


class SimilarIncidentRead(BaseModel):
    evidence_id: str  # EV-INC-<number>: cite this
    incident_id: int
    key: str  # INC-10011
    title: str
    status: IncidentStatus
    affected_system: str
    resolved_at: datetime | None
    score: float  # similarity + resolution_boost: the ranking
    similarity: float  # cosine similarity of the two incident profiles
    resolution_boost: float  # 0 without a validated resolution
    has_validated_resolution: bool
    resolution_summary: str | None  # redacted, shortened
    confirmed_root_cause_id: int | None
    confirmed_root_cause: str | None  # its title, redacted

    @classmethod
    def from_result(cls, result: SimilarIncident) -> "SimilarIncidentRead":
        incident = result.incident
        return cls(
            evidence_id=result.evidence_id,
            incident_id=incident.id,
            key=incident.external_ref,
            title=incident.title,
            status=incident.status,
            affected_system=incident.affected_system,
            resolved_at=incident.resolved_at,
            score=result.score,
            similarity=result.similarity,
            resolution_boost=result.boost,
            has_validated_resolution=result.resolution is not None,
            resolution_summary=result.resolution_summary,
            confirmed_root_cause_id=result.root_cause.id if result.root_cause else None,
            confirmed_root_cause=result.root_cause_title,
        )


class SimilarIncidentsResponse(BaseModel):
    incident_id: int
    key: str
    status: SimilarStatus  # ok, no_matches or reindexing
    message: str | None
    # The active configuration searched; None while nothing is indexed.
    embedding_config: EmbeddingConfigRead | None
    top_k: int
    min_score: float
    resolution_boost: float  # SIMILAR_INCIDENTS_RESOLUTION_BOOST
    profile: str  # the incident's redacted profile that was compared
    embedded_now: bool  # its stored profile was stale or missing, so it was embedded now
    results: list[SimilarIncidentRead]  # best first

    @classmethod
    def from_outcome(cls, outcome: SimilarOutcome) -> "SimilarIncidentsResponse":
        return cls(
            incident_id=outcome.incident.id,
            key=outcome.incident.external_ref,
            status=outcome.status,
            message=outcome.message,
            embedding_config=(
                EmbeddingConfigRead.model_validate(outcome.config) if outcome.config else None
            ),
            top_k=outcome.top_k,
            min_score=outcome.min_score,
            resolution_boost=outcome.resolution_boost,
            profile=outcome.profile,
            embedded_now=outcome.embedded_now,
            results=[SimilarIncidentRead.from_result(result) for result in outcome.results],
        )
