"""IncidentService rules, tested directly (no HTTP): status <-> resolved_at,
and time checks that combine sent and stored values."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, RuleViolation
from app.models.incident import IncidentStatus
from app.schemas.incident import IncidentCreate, IncidentUpdate
from app.services.incident_service import IncidentService

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
def service(db_session: Session) -> IncidentService:
    return IncidentService(db_session)


def new_incident(service: IncidentService, **overrides: object) -> int:
    data = {"title": "Checkout errors", "priority": "P2", "affected_system": "Web shop"}
    data.update(overrides)
    return service.create(IncidentCreate(**data)).id


@pytest.mark.parametrize("status", [IncidentStatus.RESOLVED, IncidentStatus.CLOSED])
def test_resolving_fills_resolved_at_with_now(service: IncidentService, status: str) -> None:
    incident_id = new_incident(service)
    before = datetime.now(UTC)

    incident = service.update(incident_id, IncidentUpdate(status=status))

    assert before <= incident.resolved_at <= datetime.now(UTC)


def test_resolved_at_sent_by_client_wins(service: IncidentService) -> None:
    incident_id = new_incident(service)

    incident = service.update(incident_id, IncidentUpdate(status="Resolved", resolved_at=T0))

    assert incident.resolved_at == T0


def test_closing_a_resolved_incident_keeps_resolved_at(service: IncidentService) -> None:
    incident_id = new_incident(service)
    service.update(incident_id, IncidentUpdate(status="Resolved", resolved_at=T0))

    incident = service.update(incident_id, IncidentUpdate(status="Closed"))

    assert incident.resolved_at == T0  # the fix time doesn't move when closing


@pytest.mark.parametrize("status", ["New", "In Progress", "On Hold"])
def test_reopening_clears_resolved_at(service: IncidentService, status: str) -> None:
    incident_id = new_incident(service)
    service.update(incident_id, IncidentUpdate(status="Resolved"))

    incident = service.update(incident_id, IncidentUpdate(status=status))

    assert incident.resolved_at is None


def test_other_changes_leave_resolved_at_alone(service: IncidentService) -> None:
    incident_id = new_incident(service)
    service.update(incident_id, IncidentUpdate(status="Resolved", resolved_at=T0))

    incident = service.update(incident_id, IncidentUpdate(priority="P1"))

    assert incident.resolved_at == T0


def test_new_started_at_checked_against_stored_detected_at(service: IncidentService) -> None:
    incident_id = new_incident(service, started_at=T0, detected_at=T0 + timedelta(minutes=5))

    # Moving the start after the stored detection time is impossible.
    with pytest.raises(RuleViolation) as error:
        service.update(incident_id, IncidentUpdate(started_at=T0 + timedelta(hours=1)))

    assert error.value.field == "detected_at"


def test_unknown_incident_raises_not_found(service: IncidentService) -> None:
    with pytest.raises(NotFoundError, match="Incident 424242 not found"):
        service.update(424242, IncidentUpdate(title="Anything"))
