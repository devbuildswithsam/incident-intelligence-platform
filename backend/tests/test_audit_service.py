"""AuditService helpers that don't need a database: JSON conversion, diffs, actor."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.models.incident import Incident, IncidentPriority, IncidentStatus
from app.services.audit_service import AuditService, changed_fields, snapshot, to_jsonable

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def test_to_jsonable_converts_common_types() -> None:
    value = {
        "when": T0,
        "day": date(2026, 12, 3),
        "status": IncidentStatus.ON_HOLD,
        "amount": Decimal("12.50"),
        "uid": UUID("12345678-1234-5678-1234-567812345678"),
        "tags": ("pos", "payments"),
        "nested": {"n": 1, "ok": True, "none": None},
    }

    assert to_jsonable(value) == {
        "when": "2026-12-03T10:00:00+00:00",
        "day": "2026-12-03",
        "status": "On Hold",
        "amount": "12.50",
        "uid": "12345678-1234-5678-1234-567812345678",
        "tags": ["pos", "payments"],
        "nested": {"n": 1, "ok": True, "none": None},
    }


def test_to_jsonable_rejects_unknown_types() -> None:
    with pytest.raises(TypeError, match="Cannot store object"):
        to_jsonable(object())


def test_changed_fields_keeps_only_differences() -> None:
    before = {"status": "New", "title": "Checkout down", "updated_at": T0}
    after = {"status": "Resolved", "title": "Checkout down", "updated_at": datetime.now(UTC)}

    # updated_at changes every time, so it's ignored by default.
    assert changed_fields(before, after) == ({"status": "New"}, {"status": "Resolved"})


def test_changed_fields_compares_after_conversion() -> None:
    # An enum and its stored text are the same value, so: no change.
    assert changed_fields({"status": IncidentStatus.NEW}, {"status": "New"}) == ({}, {})


def test_changed_fields_handles_added_and_removed_keys() -> None:
    assert changed_fields({"resolved_at": T0}, {"resolved_at": None}) == (
        {"resolved_at": "2026-12-03T10:00:00+00:00"},
        {"resolved_at": None},
    )


def test_snapshot_reads_all_columns_except_bookkeeping() -> None:
    incident = Incident(
        id=3,
        external_ref="INC-10003",
        title="POS slow",
        priority=IncidentPriority.P2,
        affected_system="POS",
        started_at=T0,
        created_at=T0,
        updated_at=T0,
    )

    values = snapshot(incident)

    assert values["external_ref"] == "INC-10003"
    assert values["priority"] == "P2"
    assert values["started_at"] == "2026-12-03T10:00:00+00:00"
    assert "created_at" not in values
    assert "updated_at" not in values


def test_actor_defaults_to_setting() -> None:
    assert AuditService(Session()).actor == "local-engineer"


def test_actor_can_be_given() -> None:
    assert AuditService(Session(), actor="asha").actor == "asha"
