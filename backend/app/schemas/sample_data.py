"""Format of the sample data files in sample_data/ (validated before seeding).

Stricter than the API: sample incidents must be fully consistent (a
Resolved/Closed incident has a resolved_at, an open one doesn't), because
they're the demo data everyone sees first.
"""

from typing import Annotated, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.models.incident import (
    IncidentCategory,
    IncidentEnvironment,
    IncidentPriority,
    IncidentStatus,
)
from app.schemas.incident import Description, SystemName, Title, check_time_order

DONE_STATUSES = {IncidentStatus.RESOLVED, IncidentStatus.CLOSED}

ExternalRef = Annotated[str, Field(pattern=r"^INC-\d{5,9}$")]


class SampleRootCause(BaseModel):
    """The root cause the (fictional) post-incident review confirmed (OPS-41)."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(min_length=3, max_length=200)]
    description: Annotated[str, Field(min_length=1, max_length=5000)]


class SampleIncident(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_ref: ExternalRef
    title: Title
    description: Description = ""
    priority: IncidentPriority
    status: IncidentStatus = IncidentStatus.NEW
    category: IncidentCategory = IncidentCategory.OTHER
    affected_system: SystemName
    environment: IncidentEnvironment = IncidentEnvironment.PRODUCTION
    started_at: AwareDatetime | None = None
    detected_at: AwareDatetime | None = None
    resolved_at: AwareDatetime | None = None
    # Optional (OPS-41): what the review confirmed and what fixed it, so that
    # similar-incidents search has past incidents with validated resolutions.
    root_cause: SampleRootCause | None = None
    resolution: Annotated[str, Field(min_length=1, max_length=5000)] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        check_time_order(self.started_at, self.detected_at, self.resolved_at)
        done = self.status in DONE_STATUSES
        if done and self.resolved_at is None:
            raise ValueError(f"{self.external_ref}: status {self.status} needs a resolved_at")
        if not done and self.resolved_at is not None:
            raise ValueError(f"{self.external_ref}: status {self.status} can't have a resolved_at")
        if not done and (self.root_cause or self.resolution):
            raise ValueError(
                f"{self.external_ref}: only a Resolved or Closed incident can have a "
                "confirmed root cause or a validated resolution"
            )
        return self


class SampleIncidentFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: str
    notice: str
    incidents: list[SampleIncident] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_codes(self) -> Self:
        codes = [incident.external_ref for incident in self.incidents]
        duplicates = sorted({code for code in codes if codes.count(code) > 1})
        if duplicates:
            raise ValueError(f"duplicate external_ref values: {', '.join(duplicates)}")
        return self
