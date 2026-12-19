"""The evaluation results page's API (IIAPP-10): saved runs, read only, leads and admins."""

import json

import pytest

from app.ai.evaluation import results
from app.core.config import get_settings
from app.models.user import Role
from app.services.auth_service import AuthService
from tests.test_auth import PASSWORD, auth_on, sign_in  # noqa: F401  (fixture)


def _run(run_id: str, mode: str | None, citations: float, **extra) -> dict:
    run = {"run_id": run_id, "created_at": "2026-12-19T12:00:00+00:00", "prompt_version": "rca_v2",
           "provider": "mock", "model": "mock-rca-1", "judge": False,
           "metrics": {"citation_validity": citations, "top3_accuracy": 0.0, "failed_runs": 0},
           "scenarios": [{"name": "01-disk-full", "status": "ok", "top1": False, "top3": True,
                          "citation_score": citations, "steps": 10, "trajectory_ok": True,
                          "trajectory": ["collect", "report"], "pii_leaks": 0}],
           "questions": [{"id": "pool-max-size", "answerable": True, "status": "answered",
                          "correct_behaviour": True, "citation_score": 1.0,
                          "retrieval": {"mrr": 0.5}, "faithfulness": None}],
           **extra}  # fmt: skip
    if mode:
        run["agent_mode"] = mode
    return run


@pytest.fixture
def saved(tmp_path, monkeypatch):
    """A results folder: two single runs (the older one from before agent modes), one multi."""
    folder = tmp_path / "results"
    folder.mkdir()
    for run in (
        _run("20261218-090000", None, 0.5),
        _run("20261219-100000", "single", 1.0),
        _run("20261219-110000", "multi", 0.9),
    ):
        (folder / f"{run['run_id']}.json").write_text(json.dumps(run), encoding="utf-8")
    (folder / "not-a-run.json").write_text("{}", encoding="utf-8")  # ignored
    (folder / "20261219-120000.json").write_text("broken", encoding="utf-8")  # ignored
    baseline = tmp_path / "baseline-v1"
    baseline.mkdir()
    (baseline / "integrations-off.json").write_text(
        json.dumps({"metrics": {"citation_validity": 1.0}}), encoding="utf-8"
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "evaluation_dir", tmp_path)
    monkeypatch.setattr(settings, "mcp_servers", [])
    return folder


@pytest.mark.usefixtures("saved")
def test_the_comparison_shows_the_newest_single_and_multi_next_to_the_baseline(client):
    body = client.get("/api/evaluation/comparison").json()
    assert body["baseline_name"] == "integrations-off"
    assert body["single"]["run_id"] == "20261219-100000"
    assert body["multi"]["run_id"] == "20261219-110000"
    [row] = [r for r in body["rows"] if r["key"] == "citation_validity"]
    assert row == {"section": "RCA reports", "key": "citation_validity",
                   "label": "Citation validity", "kind": "share", "baseline": 1.0,
                   "values": [1.0, 0.9]}  # fmt: skip
    sections = {r["section"] for r in body["rows"]}
    assert {"Agents", "Safety", "Operations"} <= sections


@pytest.mark.usefixtures("saved")
def test_runs_are_listed_newest_first(client):
    runs = client.get("/api/evaluation/runs").json()
    assert [r["run_id"] for r in runs] == ["20261219-110000", "20261219-100000", "20261218-090000"]
    assert runs[2]["agent_mode"] == "single"  # before IIAPP-7: the single pipeline
    assert runs[0]["scenarios"] == 1 and runs[0]["questions"] == 1


@pytest.mark.usefixtures("saved")
def test_one_run_in_detail(client):
    body = client.get("/api/evaluation/runs/20261219-110000").json()
    assert body["summary"]["agent_mode"] == "multi"
    assert body["scenarios"][0]["trajectory"] == ["collect", "report"]
    assert body["questions"][0]["mrr"] == 0.5
    [row] = [r for r in body["rows"] if r["key"] == "citation_validity"]
    assert row["baseline"] == 1.0 and row["values"] == [0.9]


@pytest.mark.usefixtures("saved")
@pytest.mark.parametrize(
    "run_id", ["20261219-999999", "not-a-run", "..%2F..%2F.env", "20261219-120000"]
)
def test_only_saved_runs_can_be_read(client, run_id):
    assert client.get(f"/api/evaluation/runs/{run_id}").status_code == 404


def test_no_runs_yet(client, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "evaluation_dir", tmp_path)
    body = client.get("/api/evaluation/comparison").json()
    assert body["single"] is None and body["multi"] is None
    assert all(r["values"] == [None, None] and r["baseline"] is None for r in body["rows"])
    assert client.get("/api/evaluation/runs").json() == []


def test_run_ids_are_timestamps_only():
    assert results.RUN_ID.fullmatch("20261219-124523")
    for bad in ("../x", "20261219-124523.json", "20261219_124523", ""):
        assert not results.RUN_ID.fullmatch(bad)


@pytest.mark.usefixtures("auth_on", "saved")
@pytest.mark.parametrize(
    ("role", "allowed"),
    [(Role.VIEWER, False), (Role.ENGINEER, False), (Role.LEAD, True), (Role.ADMIN, True)],
)
def test_only_leads_and_admins_see_the_results(client, db_session, role, allowed):
    AuthService(db_session).create_user("someone@example.com", PASSWORD, role)
    assert sign_in(client, "someone@example.com").status_code == 200
    codes = {
        client.get(path).status_code
        for path in ("/api/evaluation/comparison", "/api/evaluation/runs",
                     "/api/evaluation/runs/20261219-100000")
    }  # fmt: skip
    assert codes == ({200} if allowed else {403})
