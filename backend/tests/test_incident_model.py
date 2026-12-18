"""The incidents table in a real Postgres: defaults, generated codes, and
database-level rules. Every test's changes are rolled back (see conftest.py).
"""

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.incident import Incident, IncidentPriority, IncidentStatus

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def make_incident(**overrides: object) -> Incident:
    fields: dict[str, object] = {
        "title": "Inventory sync delayed",
        "priority": IncidentPriority.P3,
        "affected_system": "Inventory service",
    }
    fields.update(overrides)
    return Incident(**fields)


def test_insert_fills_in_defaults_and_generated_code(db_session: Session) -> None:
    incident = make_incident()
    db_session.add(incident)
    db_session.flush()  # send the INSERT; the database fills in its defaults

    assert incident.id is not None
    assert re.fullmatch(r"INC-\d{5,}", incident.external_ref)
    assert incident.status is IncidentStatus.NEW
    assert incident.description == ""
    assert incident.created_at is not None
    assert incident.created_at.tzinfo is not None  # timezone-aware


def test_codes_are_unique_and_increasing(db_session: Session) -> None:
    first, second = make_incident(), make_incident(title="Second incident")
    db_session.add_all([first, second])
    db_session.flush()

    number = lambda incident: int(incident.external_ref.removeprefix("INC-"))  # noqa: E731
    assert number(second) > number(first)


def test_round_trip_keeps_values(db_session: Session) -> None:
    db_session.add(make_incident(started_at=T0, detected_at=T0 + timedelta(minutes=4)))
    db_session.flush()
    db_session.expire_all()  # forget cached objects: really read from the DB

    stored = db_session.scalars(select(Incident)).one()

    assert stored.priority is IncidentPriority.P3
    assert stored.started_at == T0
    assert stored.detected_at - stored.started_at == timedelta(minutes=4)


def test_status_stored_as_readable_text(db_session: Session) -> None:
    db_session.add(make_incident(status=IncidentStatus.ON_HOLD))
    db_session.flush()

    raw = db_session.execute(text("SELECT status FROM incidents")).scalar_one()

    assert raw == "On Hold"


# The rules below are normally enforced by the Pydantic schemas. These tests
# insert with raw SQL to bypass Python and prove the database enforces them too.

INSERT_SQL = text(
    "INSERT INTO incidents (title, priority, affected_system, status, started_at, resolved_at) "
    "VALUES (:title, :priority, 'POS', :status, :started_at, :resolved_at)"
)
VALID_ROW = {
    "title": "Valid title",
    "priority": "P1",
    "status": "New",
    "started_at": None,
    "resolved_at": None,
}


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"priority": "P9"}, "ck_incidents_priority"),
        ({"status": "Done"}, "ck_incidents_status"),
        ({"title": "  "}, "ck_incidents_title_min_length"),
        (
            {"started_at": T0, "resolved_at": T0 - timedelta(hours=1)},
            "ck_incidents_resolved_not_before_started",
        ),
    ],
)
def test_database_rejects_invalid_rows(
    db_session: Session, overrides: dict[str, object], constraint: str
) -> None:
    # begin_nested = a savepoint, so the failed INSERT doesn't break the
    # rest of the test's transaction.
    with pytest.raises(IntegrityError, match=constraint), db_session.begin_nested():
        db_session.execute(INSERT_SQL, {**VALID_ROW, **overrides})


def test_database_accepts_valid_raw_row(db_session: Session) -> None:
    db_session.execute(INSERT_SQL, VALID_ROW)

    assert db_session.scalar(text("SELECT count(*) FROM incidents")) == 1


def test_external_ref_must_be_unique(db_session: Session) -> None:
    db_session.add(make_incident(external_ref="INC-1"))
    db_session.flush()

    with (
        pytest.raises(IntegrityError, match="uq_incidents_external_ref"),
        db_session.begin_nested(),
    ):
        db_session.add(make_incident(external_ref="INC-1"))
        db_session.flush()
