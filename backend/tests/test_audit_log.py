"""The audit log in a real Postgres.

The key promise (OPS-11 "done when"): a change and its audit event are saved
together, or not at all. Plus: the table is append-only, enforced by a trigger.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.audit_event import AuditEvent
from app.models.incident import Incident, IncidentPriority, IncidentStatus
from app.services.audit_service import AuditService, snapshot

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def make_incident(**overrides: object) -> Incident:
    fields: dict[str, object] = {
        "title": "Payment gateway timeouts",
        "priority": IncidentPriority.P1,
        "affected_system": "Payment gateway",
    }
    fields.update(overrides)
    return Incident(**fields)


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


# --- Saved together or not at all -----------------------------------------


def test_change_and_audit_event_are_saved_together(db_session: Session) -> None:
    audit = AuditService(db_session)
    incident = make_incident()
    db_session.add(incident)
    db_session.flush()  # incident.id is known now
    audit.record_created("incident", incident.id, snapshot(incident))

    db_session.commit()

    assert count(db_session, Incident) == 1
    [event] = audit.history("incident", incident.id)
    assert event.action == "incident.created"
    assert event.actor == "local-engineer"
    assert event.before is None
    assert event.after["title"] == "Payment gateway timeouts"
    assert event.after["status"] == "New"
    assert event.occurred_at is not None


def test_failed_change_also_discards_its_audit_event(db_session: Session) -> None:
    audit = AuditService(db_session)
    audit.record(action="incident.created", entity_type="incident", entity_id="pending")
    db_session.flush()  # the audit row is already sent to the database ...
    assert count(db_session, AuditEvent) == 1

    # ... then the change itself fails (resolved before it started).
    db_session.add(make_incident(started_at=T0, resolved_at=T0 - timedelta(hours=1)))
    with pytest.raises(IntegrityError, match="ck_incidents_resolved_not_before_started"):
        db_session.commit()
    db_session.rollback()

    # Neither survived: no "audited but not changed" state.
    assert count(db_session, Incident) == 0
    assert count(db_session, AuditEvent) == 0


def test_failed_audit_event_also_discards_the_change(db_session: Session) -> None:
    db_session.add(make_incident())
    db_session.flush()
    assert count(db_session, Incident) == 1

    # An audit event the database refuses (actor is required) ...
    db_session.add(
        AuditEvent(actor=None, action="incident.created", entity_type="incident", entity_id="1")
    )
    with pytest.raises(IntegrityError, match="actor"):
        db_session.commit()
    db_session.rollback()

    # ... undoes the change too: no "changed but not audited" state.
    assert count(db_session, Incident) == 0
    assert count(db_session, AuditEvent) == 0


# --- Recording changes ------------------------------------------------------


def test_record_changes_stores_only_changed_fields(db_session: Session) -> None:
    audit = AuditService(db_session)
    incident = make_incident()
    db_session.add(incident)
    db_session.flush()

    before = snapshot(incident)
    incident.status = IncidentStatus.RESOLVED
    incident.resolved_at = T0
    event = audit.record_changes(
        "incident", incident.id, before, snapshot(incident), note="Pool size increased"
    )
    db_session.commit()

    assert event is not None
    assert event.action == "incident.updated"
    assert event.before == {"resolved_at": None, "status": "New"}
    assert event.after == {"resolved_at": "2026-12-03T10:00:00+00:00", "status": "Resolved"}
    assert event.note == "Pool size increased"


def test_record_changes_with_no_changes_records_nothing(db_session: Session) -> None:
    incident = make_incident()
    db_session.add(incident)
    db_session.flush()

    result = AuditService(db_session).record_changes(
        "incident", incident.id, snapshot(incident), snapshot(incident)
    )
    db_session.flush()

    assert result is None
    assert count(db_session, AuditEvent) == 0


def test_history_is_per_record_and_oldest_first(db_session: Session) -> None:
    audit = AuditService(db_session)
    for action in ("incident.created", "incident.updated", "incident.status_changed"):
        audit.record(action=action, entity_type="incident", entity_id=1)
    audit.record(action="incident.created", entity_type="incident", entity_id=2)
    db_session.flush()

    history = audit.history("incident", 1)

    assert [event.action for event in history] == [
        "incident.created",
        "incident.updated",
        "incident.status_changed",
    ]


def test_json_is_stored_as_real_jsonb(db_session: Session) -> None:
    AuditService(db_session).record(
        action="incident.updated",
        entity_type="incident",
        entity_id=1,
        after={"status": IncidentStatus.CLOSED, "resolved_at": T0},
    )
    db_session.flush()

    # ->> reads a field inside the JSON, so Postgres can search audit data.
    status = db_session.scalar(text("SELECT after ->> 'status' FROM audit_events"))
    assert status == "Closed"


# --- Append-only (database trigger) -----------------------------------------


@pytest.mark.parametrize(
    ("statement", "operation"),
    [
        ("UPDATE audit_events SET actor = 'someone-else'", "UPDATE"),
        ("DELETE FROM audit_events", "DELETE"),
        ("TRUNCATE audit_events", "TRUNCATE"),
    ],
)
def test_audit_events_cannot_be_changed_or_deleted(
    db_session: Session, statement: str, operation: str
) -> None:
    AuditService(db_session).record(action="incident.created", entity_type="incident", entity_id=1)
    db_session.flush()

    with (
        pytest.raises(IntegrityError, match=f"append-only: {operation} is not allowed"),
        db_session.begin_nested(),
    ):
        db_session.execute(text(statement))

    [event] = db_session.scalars(select(AuditEvent)).all()
    assert event.actor == "local-engineer"  # untouched
