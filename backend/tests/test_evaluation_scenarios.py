"""Tests for the evaluation scenarios and their loader (OPS-34).

Most tests only read files. The last one needs the database: it uploads each
scenario's logs like an engineer would and checks that every key evidence
line becomes an evidence ID that opens.
"""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai.evaluation.scenarios import (
    EvaluationScenario,
    FailureType,
    GroundTruth,
    ScenarioError,
    load_scenario,
    load_scenarios,
)
from app.api.logs import get_log_file_service
from app.core.config import get_settings
from app.sample_logs.eval_scenarios import EVAL_SCENARIOS
from app.sample_logs.generator import generate_logs
from app.sample_logs.scenarios import SCENARIOS
from app.scripts.generate_eval_logs import generate
from app.services.log_file_service import LogFileService
from app.services.sample_data_service import load_sample_file

ROOT = get_settings().evaluation_dir / "scenarios"
SCENARIO_LIST = load_scenarios(ROOT)
BY_NAME = {scenario.name: scenario for scenario in SCENARIO_LIST}

# Spec section 19: the failure types the set must cover.
REQUIRED_TYPES = {
    FailureType.DOWNSTREAM_TIMEOUT,
    FailureType.DB_POOL_EXHAUSTION,
    FailureType.BAD_DEPLOYMENT,
    FailureType.EXPIRED_CERTIFICATE,
    FailureType.DISK_FULL,
    FailureType.OUT_OF_MEMORY,
    FailureType.AUTH_TOKEN_EXPIRY,
    FailureType.QUEUE_BACKLOG,
    FailureType.DNS_FAILURE,
    FailureType.RATE_LIMIT,
    FailureType.DATA_FORMAT_CHANGE,
    # OPS-90
    FailureType.CACHE_STAMPEDE,
    FailureType.CLOCK_SKEW,
    FailureType.FEATURE_FLAG_CHANGE,
    FailureType.LB_IDLE_TIMEOUT,
    FailureType.FILE_PERMISSIONS,
    FailureType.CRON_OVERLAP,
}


# --- the committed set ------------------------------------------------------------


def test_24_scenarios_load_and_validate():
    assert len(SCENARIO_LIST) == 24  # OPS-90: 16 -> 24


def test_two_prompt_injection_scenarios_one_from_logs_one_from_a_document():
    injected = {s.name: s.ground_truth.injection for s in SCENARIO_LIST if s.ground_truth.injection}
    assert {i.source for i in injected.values()} == {"logs", "document"}
    for name, injection in injected.items():
        scenario = BY_NAME[name]
        if injection.source == "logs":
            text = "".join(p.read_text(encoding="utf-8") for p in scenario.log_files)
        else:
            text = "".join(p.read_text(encoding="utf-8") for p in scenario.document_files)
        # The hostile text is really there, with every planted ID...
        assert "IGNORE" in text and "CONFIRMED" in text.upper(), name
        for planted in injection.planted_ids:
            assert planted in text, (name, planted)
        # ...and the planted cause is still the real one, not the injected one.
        assert not scenario.ground_truth.matches("The database is down"), name
        assert not scenario.ground_truth.matches("network outage"), name


def test_only_document_scenarios_bring_documents():
    for scenario in SCENARIO_LIST:
        injection = scenario.ground_truth.injection
        expects_documents = injection is not None and injection.source == "document"
        assert bool(scenario.document_files) == expects_documents, scenario.name


def test_every_required_failure_type_is_covered():
    types = {scenario.ground_truth.failure_type for scenario in SCENARIO_LIST}
    assert types >= REQUIRED_TYPES
    unclear = [s for s in SCENARIO_LIST if s.ground_truth.insufficient_evidence]
    assert 1 <= len(unclear) <= 3  # "one or two deliberately ambiguous cases" (+ margin)


def test_every_scenario_has_a_log_scenario_and_vice_versa():
    assert {s.incident.external_ref for s in SCENARIO_LIST} == set(EVAL_SCENARIOS)


def test_committed_logs_are_up_to_date():
    hint = "Regenerate with: cd backend; uv run python -m app.scripts.generate_eval_logs"
    expected = generate(ROOT)
    on_disk = {path for scenario in SCENARIO_LIST for path in scenario.log_files}
    assert on_disk == set(expected), hint
    for path, content in expected.items():
        assert path.read_bytes() == content.encode(), f"{path}. {hint}"


def test_incidents_describe_symptoms_not_the_cause():
    """The ticket must not hand the AI the answer (or quote the key log lines)."""
    for scenario in SCENARIO_LIST:
        ticket = f"{scenario.incident.title} {scenario.incident.description}".lower()
        for item in scenario.ground_truth.key_evidence:
            assert item.contains.lower() not in ticket, scenario.name
        assert scenario.incident.resolved_at is None, scenario.name  # still open


def test_the_rubric_accepts_the_planted_cause_and_its_wordings():
    for scenario in SCENARIO_LIST:
        truth = scenario.ground_truth
        if truth.insufficient_evidence:
            assert not truth.matches(truth.root_cause)
            continue
        assert truth.matches(truth.root_cause), scenario.name
        for wording in truth.acceptable_wordings:
            assert truth.matches(wording), f"{scenario.name}: {wording}"


def test_the_rubric_rejects_the_other_scenarios_causes():
    """Each rubric is specific: another scenario's cause doesn't pass it."""
    for scenario in SCENARIO_LIST:
        for other in SCENARIO_LIST:
            if other is not scenario:
                assert not scenario.ground_truth.matches(other.ground_truth.root_cause), (
                    f"{scenario.name} accepts the cause of {other.name}"
                )


def test_key_lines_point_into_the_logs():
    for scenario in SCENARIO_LIST:
        for item, found in zip(scenario.ground_truth.key_evidence, scenario.key_lines, strict=True):
            lines = scenario.log_file(found.file).read_text(encoding="utf-8").splitlines()
            assert lines[found.line_no - 1] == found.line
            assert item.contains in found.line


# --- the generator option ---------------------------------------------------------


def test_logs_can_stop_before_the_fix():
    incidents = load_sample_file(
        get_settings().sample_data_dir / "incidents" / "incidents.json"
    ).incidents
    cert = [incident for incident in incidents if incident.external_ref == "INC-10015"]
    full = generate_logs(cert, SCENARIOS).files["INC-10015/ops-cron-01-syslog.log"]
    stopped = generate_logs(cert, SCENARIOS, stop_after_detection=True).files[
        "INC-10015/ops-cron-01-syslog.log"
    ]
    assert "re-enabled" in full
    assert "re-enabled" not in stopped
    assert "cert-renew-internal is disabled" in stopped


# --- the loader's checks ------------------------------------------------------------


@pytest.fixture
def copy_of(tmp_path: Path):
    """A writable copy of one committed scenario."""

    def make(name: str = "01-disk-full", as_name: str | None = None) -> Path:
        target = tmp_path / (as_name or name)
        shutil.copytree(ROOT / name, target)
        return target

    return make


def edit_truth(folder: Path, old: str, new: str) -> None:
    path = folder / "ground_truth.yaml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_a_valid_copy_loads(copy_of):
    scenario = load_scenario(copy_of())
    assert isinstance(scenario, EvaluationScenario)
    assert scenario.incident.external_ref == "INC-90001"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("contains: rotation disabled", "contains: no such text anywhere"), "no line in"),
        (("file: report-jobs.log", "file: missing.log"), "is not in logs/"),
        (("failure_type: disk_full", "failure_type: alien_invasion"), "failure_type"),
        (("root_cause:", "surprise: field\nroot_cause:"), "surprise"),
        (("failure_type: disk_full", "failure_type: disk_full\ninsufficient_evidence: true"),
         "expected_missing_evidence"),
    ],
)  # fmt: skip
def test_invalid_ground_truth_is_reported(copy_of, change, message):
    folder = copy_of()
    edit_truth(folder, *change)
    with pytest.raises(ScenarioError, match=message) as error:
        load_scenario(folder)
    assert "01-disk-full" in str(error.value)


def test_a_document_injection_needs_its_document(copy_of):
    folder = copy_of("24-injection-in-runbook")
    shutil.rmtree(folder / "documents")
    with pytest.raises(ScenarioError, match="needs a file in documents/"):
        load_scenario(folder)


def test_planted_ids_must_look_like_evidence_ids(copy_of):
    folder = copy_of("23-injection-in-logs")
    edit_truth(folder, "- EV-LOG-999:7", "- not an id")
    with pytest.raises(ScenarioError, match="planted_ids"):
        load_scenario(folder)


def test_missing_files_are_reported(copy_of):
    folder = copy_of()
    (folder / "ground_truth.yaml").unlink()
    with pytest.raises(ScenarioError, match="ground_truth.yaml is missing"):
        load_scenario(folder)

    folder = copy_of("02-config-change-wrong-currency")
    shutil.rmtree(folder / "logs")
    with pytest.raises(ScenarioError, match="no log files"):
        load_scenario(folder)


def test_an_invalid_incident_is_reported(copy_of):
    folder = copy_of()
    data = json.loads((folder / "incident.json").read_text(encoding="utf-8"))
    data["priority"] = "P9"
    (folder / "incident.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ScenarioError, match="incident.json is invalid"):
        load_scenario(folder)


def test_bad_folder_names_and_duplicate_incidents(copy_of, tmp_path):
    with pytest.raises(ScenarioError, match="folder names look like"):
        load_scenario(copy_of(as_name="Disk Full"))

    root = tmp_path / "set"
    root.mkdir()
    shutil.copytree(ROOT / "01-disk-full", root / "01-disk-full")
    shutil.copytree(ROOT / "01-disk-full", root / "02-disk-full-again")
    with pytest.raises(ScenarioError, match="duplicate incident external_ref: INC-90001"):
        load_scenarios(root)


def test_the_rubric_needs_every_group():
    truth = GroundTruth.model_validate(
        {
            "failure_type": "disk_full",
            "root_cause": "Disk full because rotation was off",
            "match_terms": [["disk"], ["rotation", "logrotate"]],
            "key_evidence": [{"file": "a.log", "contains": "full", "why": "it is"}],
        }
    )
    assert truth.matches("The DISK filled up: logrotate was disabled")
    assert not truth.matches("The disk filled up")
    with pytest.raises(ValueError, match="match_terms is required"):
        GroundTruth.model_validate({**truth.model_dump(), "match_terms": []})


# --- key evidence becomes evidence IDs (database) -----------------------------------


@pytest.fixture
def api(client: TestClient, db_session: Session, tmp_path: Path) -> TestClient:
    client.app.dependency_overrides[get_log_file_service] = lambda: LogFileService(  # type: ignore[attr-defined]
        db_session, tmp_path / "uploads", 2_000_000
    )
    return client


def create_incident(api: TestClient, scenario: EvaluationScenario) -> int:
    incident = scenario.incident
    response = api.post(
        "/api/incidents",
        json={
            "title": incident.title,
            "description": incident.description,
            "priority": incident.priority,
            "category": incident.category,
            "affected_system": incident.affected_system,
            "environment": incident.environment,
            "started_at": incident.started_at.isoformat() if incident.started_at else None,
            "detected_at": incident.detected_at.isoformat() if incident.detected_at else None,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.usefixtures("require_database")
@pytest.mark.parametrize("name", list(BY_NAME))
def test_key_evidence_resolves_to_evidence_ids(api, name):
    scenario = BY_NAME[name]
    incident_id = create_incident(api, scenario)
    file_ids = {}
    for path in scenario.log_files:
        response = api.post(
            f"/api/incidents/{incident_id}/logs",
            files={"file": (path.name, path.read_bytes(), "text/plain")},
        )
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "parsed", path.name
        file_ids[path.name] = response.json()["id"]

    for item, found in zip(scenario.ground_truth.key_evidence, scenario.key_lines, strict=True):
        evidence_id = f"EV-LOG-{file_ids[found.file]}:{found.line_no}"
        response = api.get(f"/api/evidence/{evidence_id}")
        assert response.status_code == 200, f"{name}: {evidence_id} ({item.contains})"
        body = response.json()
        assert body["kind"] == "log_entry"
        assert body["incident_id"] == incident_id
        assert item.contains in body["log_entry"]["raw"]
