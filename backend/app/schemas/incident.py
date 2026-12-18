"""Pydantic schemas for incidents: the shapes of data going in and out of the API.

- IncidentCreate: what a user sends to create an incident.
- IncidentUpdate: what a user sends to change one. Every field is optional:
  only the fields you send are changed.
- IncidentRead:   what the API returns.

The SQLAlchemy model (app/models/incident.py) describes the *table*; these
describe the *API*. Keeping them separate means a column can exist in the
database without being exposed or editable through the API (e.g. id,
external_ref, created_at can never be set by a client).
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.models.incident import (
    IncidentCategory,
    IncidentEnvironment,
    IncidentPriority,
    IncidentStatus,
)

# Leading/trailing spaces are removed before the length is checked,
# so "   " is rejected as too short rather than accepted as a title.
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
SystemName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, Field(max_length=10_000)]

# Clocks on different machines disagree a little, so allow a few minutes.
FUTURE_TOLERANCE = timedelta(minutes=5)


def _not_in_future(value: datetime) -> datetime:
    if value > datetime.now(UTC) + FUTURE_TOLERANCE:
        raise ValueError("cannot be in the future")
    return value


# A timezone-aware time that isn't in the future: an incident can't have
# started, been detected or been resolved yet-to-come. AfterValidator runs
# after the normal parsing, and its error is reported on the field itself.
PastTime = Annotated[AwareDatetime, AfterValidator(_not_in_future)]


def check_time_order(
    started_at: datetime | None,
    detected_at: datetime | None,
    resolved_at: datetime | None,
) -> None:
    """An incident can't be noticed or fixed before it started."""
    if started_at is None:
        return
    if detected_at is not None and detected_at < started_at:
        raise ValueError("detected_at cannot be before started_at")
    if resolved_at is not None and resolved_at < started_at:
        raise ValueError("resolved_at cannot be before started_at")


class IncidentCreate(BaseModel):
    # Unknown fields (typos, or attempts to set id / external_ref) are errors,
    # not silently ignored.
    model_config = ConfigDict(extra="forbid")

    title: Title
    description: Description = ""
    priority: IncidentPriority
    category: IncidentCategory = IncidentCategory.OTHER
    affected_system: SystemName
    environment: IncidentEnvironment = IncidentEnvironment.PRODUCTION
    # The time must include a timezone ("...Z" or "+05:30"): a bare
    # "2026-12-03T10:00" is ambiguous (whose 10:00?), so it's rejected.
    # And it can't be in the future (PastTime).
    started_at: PastTime | None = None
    detected_at: PastTime | None = None
    # No status / resolved_at here: every new incident starts as "New".

    @model_validator(mode="after")
    def _times_in_order(self) -> Self:
        check_time_order(self.started_at, self.detected_at, None)
        return self


# Fields that may be left out of an update, but can't be set to null.
_REQUIRED_WHEN_SENT = (
    "title",
    "description",
    "priority",
    "status",
    "category",
    "affected_system",
    "environment",
)


class IncidentUpdate(BaseModel):
    """A partial update: send only the fields that change.

    `{"status": "Resolved"}` changes the status and nothing else. Times can be
    cleared by sending null (e.g. `{"resolved_at": null}` after reopening).
    """

    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    description: Description | None = None
    priority: IncidentPriority | None = None
    status: IncidentStatus | None = None
    category: IncidentCategory | None = None
    affected_system: SystemName | None = None
    environment: IncidentEnvironment | None = None
    started_at: PastTime | None = None
    detected_at: PastTime | None = None
    resolved_at: PastTime | None = None

    @model_validator(mode="after")
    def _no_nulls_for_required_fields(self) -> Self:
        # model_fields_set = the fields the client actually sent. "Left out"
        # means "don't change"; an explicit null for these fields is an error.
        for name in _REQUIRED_WHEN_SENT:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    @model_validator(mode="after")
    def _times_in_order(self) -> Self:
        # Only checks the times sent together in this update. The service
        # (OPS-12) also checks them against the incident's stored times, and
        # the database CHECK constraints catch anything that slips through.
        check_time_order(self.started_at, self.detected_at, self.resolved_at)
        return self


class IncidentRead(BaseModel):
    # from_attributes: build it straight from an Incident model object.
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_ref: str
    title: str
    description: str
    priority: IncidentPriority
    status: IncidentStatus
    category: IncidentCategory
    affected_system: str
    environment: IncidentEnvironment
    started_at: datetime | None
    detected_at: datetime | None
    resolved_at: datetime | None
    # OPS-80: the alert that opened the incident (all null when a person did).
    trigger_source: str | None = None
    trigger_key: str | None = None
    trigger_state: str | None = None
    trigger_seen_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


# --- Listing ---------------------------------------------------------------

# Columns the list can be sorted by. "-" in front means newest/highest first.
# Only these exact values are accepted, so user input never reaches SQL as-is.
IncidentSort = Literal[
    "created_at",
    "-created_at",
    "updated_at",
    "-updated_at",
    "started_at",
    "-started_at",
    "priority",
    "-priority",
    "status",
    "-status",
    "title",
    "-title",
]

MAX_PAGE_SIZE = 100


class IncidentListParams(BaseModel):
    """Query parameters of GET /api/incidents.

    Example: /api/incidents?q=timeout&status=New&status=On Hold&page=2&sort=-priority
    Repeating a filter means "any of these" (status is New OR On Hold).
    """

    # Unknown query parameters (typos like ?stauts=New) are errors, not ignored.
    model_config = ConfigDict(extra="forbid")

    q: Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=200)] = Field(
        default=None, description="Search text: title, description or INC- code"
    )
    status: list[IncidentStatus] = []
    priority: list[IncidentPriority] = []
    category: list[IncidentCategory] = []
    environment: list[IncidentEnvironment] = []
    page: int = Field(default=1, ge=1, le=10_000)
    page_size: int = Field(default=20, ge=1, le=MAX_PAGE_SIZE)
    sort: IncidentSort = "-created_at"


class IncidentListResponse(BaseModel):
    items: list[IncidentRead]
    total: int  # matching incidents across all pages
    page: int
    page_size: int
