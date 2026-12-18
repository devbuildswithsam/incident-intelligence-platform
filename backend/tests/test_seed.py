"""Sample data: the file is valid, seeding is idempotent and audited, and the
INC- counter continues after the seeded codes."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.audit_event import AuditEvent
from app.models.feedback import ValidatedResolution
from app.models.incident import Incident, IncidentPriority, IncidentStatus
from app.models.root_cause import RootCause, RootCauseSource, RootCauseStatus
from app.schemas.incident import IncidentCreate
from app.schemas.sample_data import SampleIncidentFile
from app.scripts import seed
from app.services.incident_service import IncidentService
from app.services.sample_data_service import SampleDataService, load_sample_file

SAMPLE_FILE = get_settings().sample_data_dir / "incidents" / "incidents.json"


@pytest.fixture(scope="module")
def sample() -> SampleIncidentFile:
    return load_sample_file(SAMPLE_FILE)


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


# --- The sample file itself (no database) ------------------------------------


def test_sample_file_is_valid_and_varied(sample: SampleIncidentFile) -> None:
    assert len(sample.incidents) == 15
    assert "fictional" in sample.company.lower()
    assert {i.status for i in sample.incidents} == set(IncidentStatus)  # every status
    assert {i.priority for i in sample.incidents} == set(IncidentPriority)  # every priority


def test_sample_file_contains_the_spec_examples(sample: SampleIncidentFile) -> None:
    by_code = {incident.external_ref: incident for incident in sample.incidents}

    assert by_code["INC-10025"].title == "POS transactions failing intermittently"
    assert "connection pool" in by_code["INC-10011"].description
    assert by_code["INC-10011"].status is IncidentStatus.CLOSED


def write_file(tmp_path: Path, incidents: list[dict[str, Any]]) -> Path:
    path = tmp_path / "incidents.json"
    path.write_text(
        json.dumps(
            {"company": "Test Co (fictional)", "notice": "fictional", "incidents": incidents}
        ),
        encoding="utf-8",
    )
    return path


def incident(**overrides: Any) -> dict[str, Any]:
    data = {"external_ref": "INC-20001", "title": "Valid title", "priority": "P2"}
    data.update(affected_system="Test system", **overrides)
    return data


@pytest.mark.parametrize(
    ("incidents", "message"),
    [
        ([incident(), incident()], "duplicate external_ref values: INC-20001"),
        ([incident(status="Resolved")], "needs a resolved_at"),
        ([incident(resolved_at="2026-11-01T10:00:00Z")], "can't have a resolved_at"),
        ([incident(external_ref="INC-12")], "external_ref"),
        ([incident(priority="P9")], "priority"),
        ([incident(resolution="Restarted it.")], "only a Resolved or Closed incident"),
        ([], "incidents"),
    ],
)
def test_invalid_sample_files_are_rejected(
    tmp_path: Path, incidents: list[dict[str, Any]], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        load_sample_file(write_file(tmp_path, incidents))


# --- Seeding into the (rolled-back) test database ------------------------------


def test_seed_creates_all_then_nothing_on_second_run(
    db_session: Session, sample: SampleIncidentFile
) -> None:
    service = SampleDataService(db_session)

    first = service.seed_incidents(sample)
    second = service.seed_incidents(sample)

    assert len(first.created) == 15
    assert first.skipped == []
    assert second.created == []
    assert len(second.skipped) == 15
    assert count(db_session, Incident) == 15
    # 15 incidents, plus 6 past incidents' confirmed causes and validated resolutions.
    assert len(first.resolved) == 6 and second.resolved == []
    assert count(db_session, RootCause) == 6
    assert count(db_session, ValidatedResolution) == 6
    assert count(db_session, AuditEvent) == 15 + 6 + 6  # no duplicate audit events either


def test_seeded_incidents_keep_their_values(
    db_session: Session, sample: SampleIncidentFile
) -> None:
    SampleDataService(db_session).seed_incidents(sample)

    pos = db_session.scalars(select(Incident).where(Incident.external_ref == "INC-10025")).one()

    assert pos.status is IncidentStatus.NEW
    assert pos.affected_system == "Retail POS application"
    assert pos.created_at == pos.detected_at  # listed by when it was detected


def test_each_seeded_incident_has_an_audit_event(
    db_session: Session, sample: SampleIncidentFile
) -> None:
    SampleDataService(db_session).seed_incidents(sample)

    events = db_session.scalars(select(AuditEvent)).all()

    assert {event.action for event in events} == {
        "incident.created",
        "root_cause.created",  # OPS-41: past incidents' confirmed causes ...
        "validated_resolution.saved",  # ... and validated resolutions
    }
    assert len([e for e in events if e.action == "incident.created"]) == 15
    assert {event.actor for event in events} == {"seed"}
    assert all("Synthetic sample data" in event.note for event in events)


def test_existing_incidents_are_skipped_not_overwritten(
    db_session: Session, sample: SampleIncidentFile
) -> None:
    db_session.add(
        Incident(
            external_ref="INC-10001",
            title="My own edited title",
            priority=IncidentPriority.P4,
            affected_system="Mine",
        )
    )
    db_session.flush()

    result = SampleDataService(db_session).seed_incidents(sample)

    assert result.skipped == ["INC-10001"]
    assert len(result.created) == 14
    mine = db_session.scalars(select(Incident).where(Incident.external_ref == "INC-10001")).one()
    assert mine.title == "My own edited title"


def test_past_incidents_get_their_confirmed_cause_and_validated_resolution(
    db_session: Session, sample: SampleIncidentFile
) -> None:
    SampleDataService(db_session).seed_incidents(sample)

    past = db_session.scalars(select(Incident).where(Incident.external_ref == "INC-10011")).one()
    [cause] = db_session.scalars(select(RootCause).where(RootCause.incident_id == past.id)).all()
    resolution = db_session.scalars(
        select(ValidatedResolution).where(ValidatedResolution.incident_id == past.id)
    ).one()

    assert cause.status is RootCauseStatus.CONFIRMED
    assert cause.source is RootCauseSource.ENGINEER  # a past human decision, not the AI's
    assert "post-incident review" in cause.status_note
    assert resolution.root_cause_id == cause.id
    assert "pool from 20 to 50" in resolution.text


def test_an_engineers_resolution_is_never_overwritten(
    db_session: Session, sample: SampleIncidentFile
) -> None:
    mine = Incident(
        external_ref="INC-10011",
        title="Payment gateway timeouts",
        priority=IncidentPriority.P1,
        affected_system="Payment gateway",
    )
    db_session.add(mine)
    db_session.flush()
    db_session.add(
        ValidatedResolution(
            incident_id=mine.id, text="My own resolution", created_by="me", updated_by="me"
        )
    )
    db_session.flush()

    result = SampleDataService(db_session).seed_incidents(sample)

    assert "INC-10011" in result.skipped and "INC-10011" not in result.resolved
    assert len(result.resolved) == 5
    texts = db_session.scalars(
        select(ValidatedResolution.text).where(ValidatedResolution.incident_id == mine.id)
    ).all()
    assert texts == ["My own resolution"]


def test_next_incident_gets_a_code_after_the_seeded_ones(
    db_session: Session, sample: SampleIncidentFile
) -> None:
    SampleDataService(db_session).seed_incidents(sample)

    created = IncidentService(db_session).create(
        IncidentCreate(title="Brand new incident", priority="P3", affected_system="POS")
    )

    # The counter isn't rolled back between tests, so it may be even higher.
    assert int(created.external_ref.removeprefix("INC-")) > 10025


# --- The command ---------------------------------------------------------------


def test_command_rejects_invalid_file_and_loads_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_file(tmp_path, [incident(priority="P9")])

    assert seed.main(["--file", str(path)]) == 1
    assert "Nothing was loaded" in capsys.readouterr().out


def test_command_reports_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert seed.main(["--file", str(tmp_path / "missing.json")]) == 1
    assert "Sample file not found" in capsys.readouterr().out


def test_command_refuses_production(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    production = Settings(_env_file=None, app_env="production", database_url="postgresql://x/y")
    monkeypatch.setattr(seed, "get_settings", lambda: production)

    assert seed.main([]) == 1
    assert "Refusing" in capsys.readouterr().out
