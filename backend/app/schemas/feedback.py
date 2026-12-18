"""Pydantic schemas for report feedback and validated resolutions (OPS-33)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.feedback import Rating


class FeedbackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: Rating
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    report_id: int | None
    incident_id: int
    rating: Rating
    comment: str | None
    schema_version: str
    prompt_version: str
    model: str
    created_by: str
    created_at: datetime


class PromptFeedbackSummary(BaseModel):
    """How engineers rated the reports of one prompt version."""

    prompt_version: str
    useful: int
    partly: int
    not_useful: int
    total: int
    useful_share: float  # useful / total, 0..1


class ResolutionSave(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=3, max_length=5000)
    root_cause_id: int | None = Field(default=None, ge=1, le=2_147_483_647)


class ResolutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    text: str
    root_cause_id: int | None
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
