"""API shapes for timeline markers (changes engineers add to an incident)."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.models.timeline_marker import MarkerKind
from app.schemas.incident import PastTime

MarkerTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]


def _blank_to_none(value: object) -> object:
    """Empty or whitespace-only details mean "no details"."""
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


# max_length is on the text itself: None (no details) has no length.
MarkerDetails = Annotated[
    Annotated[str, Field(max_length=2000)] | None, BeforeValidator(_blank_to_none)
]


class MarkerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # When the change happened. With a time zone, and not in the future (a
    # marker records something that already happened).
    time: PastTime
    kind: MarkerKind
    title: MarkerTitle
    details: MarkerDetails = None


class MarkerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    evidence_id: str  # EV-MRK-<id>
    time: datetime
    kind: MarkerKind
    title: str
    details: str | None
    created_by: str
    created_at: datetime
