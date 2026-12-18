"""Validation rules of the incident schemas. No database needed."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.models.incident import (
    Incident,
    IncidentCategory,
    IncidentEnvironment,
    IncidentPriority,
    IncidentStatus,
)
from app.schemas.incident import IncidentCreate, IncidentRead, IncidentUpdate

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def valid_create(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "title": "POS transactions failing intermittently",
        "priority": "P1",
        "affected_system": "Retail POS application",
    }
    data.update(overrides)
    return data


# --- IncidentCreate --------------------------------------------------------


def test_create_minimal_uses_defaults() -> None:
    incident = IncidentCreate(**valid_create())

    assert incident.priority is IncidentPriority.P1
    assert incident.category is IncidentCategory.OTHER
    assert incident.environment is IncidentEnvironment.PRODUCTION
    assert incident.description == ""


def test_create_strips_whitespace_from_title() -> None:
    assert IncidentCreate(**valid_create(title="  Checkout down  ")).title == "Checkout down"


@pytest.mark.parametrize("title", ["", "  ", "ab", "   ab   ", "x" * 201])
def test_create_rejects_bad_title_length(title: str) -> None:
    with pytest.raises(ValidationError, match="title"):
        IncidentCreate(**valid_create(title=title))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("priority", "P9"),
        ("priority", "p1"),  # values are case-sensitive
        ("category", "hardware"),
        ("environment", "prod"),
    ],
)
def test_create_rejects_unknown_choice(field: str, value: str) -> None:
    with pytest.raises(ValidationError, match=field):
        IncidentCreate(**valid_create(**{field: value}))


@pytest.mark.parametrize("field", ["title", "priority", "affected_system"])
def test_create_requires_field(field: str) -> None:
    data = valid_create()
    del data[field]

    with pytest.raises(ValidationError, match=field):
        IncidentCreate(**data)


@pytest.mark.parametrize("field", ["id", "external_ref", "status", "created_at", "titel"])
def test_create_rejects_fields_clients_may_not_set(field: str) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        IncidentCreate(**valid_create(**{field: "x"}))


def test_create_rejects_time_without_timezone() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        IncidentCreate(**valid_create(started_at="2026-12-01T10:00:00"))


def test_create_accepts_times_with_timezone() -> None:
    incident = IncidentCreate(
        **valid_create(started_at="2026-12-01T10:00:00+05:30", detected_at="2026-12-01T05:00:00Z")
    )

    # 10:00 in India is 04:30 UTC, so detection at 05:00 UTC is after the start.
    assert incident.detected_at > incident.started_at


def test_create_rejects_detected_before_started() -> None:
    with pytest.raises(ValidationError, match="detected_at cannot be before started_at"):
        IncidentCreate(**valid_create(started_at=T0, detected_at=T0 - timedelta(minutes=1)))


# --- IncidentUpdate --------------------------------------------------------


def test_update_with_only_some_fields() -> None:
    update = IncidentUpdate(status="Resolved")

    assert update.status is IncidentStatus.RESOLVED
    # Only the fields actually sent count as changes.
    assert update.model_dump(exclude_unset=True) == {"status": IncidentStatus.RESOLVED}


def test_update_rejects_unknown_status() -> None:
    with pytest.raises(ValidationError, match="status"):
        IncidentUpdate(status="Done")


@pytest.mark.parametrize("field", ["title", "priority", "status", "affected_system"])
def test_update_rejects_null_for_required_field(field: str) -> None:
    with pytest.raises(ValidationError, match=f"{field} cannot be null"):
        IncidentUpdate(**{field: None})


def test_update_can_clear_a_time() -> None:
    update = IncidentUpdate(resolved_at=None)

    assert update.model_dump(exclude_unset=True) == {"resolved_at": None}


def test_update_rejects_resolved_before_started() -> None:
    with pytest.raises(ValidationError, match="resolved_at cannot be before started_at"):
        IncidentUpdate(started_at=T0, resolved_at=T0 - timedelta(hours=1))


def test_update_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        IncidentUpdate(external_ref="INC-1")


# --- IncidentRead ----------------------------------------------------------


def test_read_built_from_model_object() -> None:
    incident = Incident(
        id=7,
        external_ref="INC-10007",
        title="Payments API timeouts",
        description="Card payments time out at checkout.",
        priority=IncidentPriority.P2,
        status=IncidentStatus.IN_PROGRESS,
        category=IncidentCategory.APPLICATION,
        affected_system="Payment gateway",
        environment=IncidentEnvironment.PRODUCTION,
        started_at=T0,
        detected_at=None,
        resolved_at=None,
        created_at=T0,
        updated_at=T0,
    )

    data = IncidentRead.model_validate(incident).model_dump(mode="json")

    assert data["external_ref"] == "INC-10007"
    assert data["status"] == "In Progress"  # the stored value, not the Python name
    assert data["started_at"] == "2026-12-01T10:00:00Z"


# --- No times in the future (OPS-15) ----------------------------------------


@pytest.mark.parametrize("field", ["started_at", "detected_at"])
def test_create_rejects_time_in_the_future(field: str) -> None:
    tomorrow = datetime.now(UTC) + timedelta(days=1)

    with pytest.raises(ValidationError, match="cannot be in the future") as error:
        IncidentCreate(**valid_create(**{field: tomorrow}))

    assert error.value.errors()[0]["loc"] == (field,)  # reported on the field itself


def test_create_allows_small_clock_difference() -> None:
    # Two minutes "ahead" is within the 5-minute tolerance for clock skew.
    soon = datetime.now(UTC) + timedelta(minutes=2)

    assert IncidentCreate(**valid_create(started_at=soon)).started_at == soon


def test_update_rejects_resolved_at_in_the_future() -> None:
    with pytest.raises(ValidationError, match="cannot be in the future"):
        IncidentUpdate(resolved_at=datetime.now(UTC) + timedelta(hours=3))
