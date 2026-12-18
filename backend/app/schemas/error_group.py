"""API shape of an error group."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.log_entry import LogLevel


class ErrorGroupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    evidence_id: str  # EV-GRP-<incident>-<fingerprint>
    rank: int
    template: str
    service: str | None
    level: LogLevel | None
    count: int
    first_seen: datetime | None
    last_seen: datetime | None
    sample_entry_ids: list[int]
    # The same samples as EV-LOG IDs (file and line), filled in by the routes.
    sample_evidence_ids: list[str] = []
    last_entry_id: int | None
    count_before: int
    count_during: int
    is_spike: bool
    computed_at: datetime
