"""Tests for the retrieval evaluation (OPS-45).

The metric functions and the ground-truth checks need nothing. The last
tests run scenarios on the real pipeline (database) with the evaluation
corpus and check what the runner measures.
"""

import json
import os
import re

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.evaluation import run as runner
from app.ai.evaluation.corpus import CORPUS_VERSION, corpus_settings
from app.ai.evaluation.metrics import (
    RETRIEVAL_METRICS,
    ScenarioResult,
    compare,
    markdown,
    recall_at_k,
    reciprocal_rank,
    retrieval_scorecard,
    score_ranking,
    scorecard,
)
from app.ai.evaluation.retrieval import in_section
from app.ai.evaluation.scenarios import GroundTruth, load_scenarios
from app.core.config import get_settings
from app.models.feedback import ValidatedResolution
from app.models.incident import Incident, IncidentStatus
from app.models.knowledge import KnowledgeChunk
from app.services.document_service import DocumentService
from app.services.sample_data_service import SampleDataService, load_sample_file

SETTINGS = get_settings()
SCENARIOS = {s.name: s for s in load_scenarios(SETTINGS.evaluation_dir / "scenarios")}
DOCUMENTS_DIR = SETTINGS.sample_data_dir / "documents"
MANIFEST = json.loads((DOCUMENTS_DIR / "manifest.json").read_text(encoding="utf-8"))
SAMPLE_INCIDENTS = json.loads(
    (SETTINGS.sample_data_dir / "incidents" / "incidents.json").read_text(encoding="utf-8")
)["incidents"]


# --- the metric functions -----------------------------------------------------------------


def test_recall_at_k_counts_expected_targets_in_the_first_k():
    ranked = [set(), {"a"}, set(), {"b"}, {"a"}]
    assert recall_at_k(ranked, {"a", "b"}, 1) == 0.0
    assert recall_at_k(ranked, {"a", "b"}, 3) == 0.5
    assert recall_at_k(ranked, {"a", "b"}, 5) == 1.0
    assert recall_at_k(ranked, {"a", "c"}, 10) == 0.5  # k longer than the list is fine
    assert recall_at_k([], {"a"}, 3) == 0.0
    assert recall_at_k(ranked, set(), 3) is None  # nothing expected: no score


def test_reciprocal_rank_is_one_over_the_first_relevant_rank():
    assert reciprocal_rank([{"a"}, set()], {"a"}) == 1.0
    assert reciprocal_rank([set(), set(), {"b"}], {"a", "b"}) == round(1 / 3, 4)
    assert reciprocal_rank([set(), {"x"}], {"a"}) == 0.0
    assert reciprocal_rank([{"a"}], []) is None


def test_score_ranking_measures_what_survives_the_floors():
    ranked = [{"a"}, set(), {"b"}, set()]
    survives = [True, True, False, False]
    scores = score_ranking(ranked, survives, {"a", "b"})
    assert scores == {
        "recall@3": 1.0,
        "recall@5": 1.0,
        "hit@3": 1.0,
        "hit@5": 1.0,
        "mrr": 1.0,
        "ndcg@5": 0.9197,  # a at rank 1, b at rank 3 (ideal: ranks 1 and 2), IIAPP-4
        "after_floors": 0.5,  # b ranked third but scored under the floor
        "irrelevant_after_floors": 1,  # the second item got through and is noise
    }
    nothing = score_ranking([set(), set()], [True, False], [])
    assert nothing["mrr"] is None and nothing["after_floors"] is None
    assert nothing["irrelevant_after_floors"] == 1


def _result(name: str, retrieval: dict | None) -> ScenarioResult:
    return ScenarioResult(name=name, external_ref="INC-90001", failure_type="disk_full",
                          insufficient_evidence=False, retrieval=retrieval)  # fmt: skip


def _level(mrr, recall=None, noise=0) -> dict:
    return {"expected": [] if mrr is None else ["x"], "recall@3": recall, "recall@5": recall,
            "mrr": mrr, "after_floors": recall, "irrelevant_after_floors": noise}  # fmt: skip


def test_scenarios_that_expect_nothing_dont_count_in_the_averages():
    results = [
        _result("a", {"documents": _level(1.0, 1.0), "sections": _level(0.5, 0.5),
                      "incidents": _level(None, noise=2)}),
        _result("b", {"documents": _level(0.0, 0.0), "sections": _level(None),
                      "incidents": _level(None)}),
        _result("c", None),  # rca_v1: nothing measured
    ]  # fmt: skip
    card = retrieval_scorecard(results)
    assert card["documents_counted"] == 2 and card["documents_mrr"] == 0.5
    assert card["sections_counted"] == 1 and card["sections_recall@3"] == 0.5
    assert card["incidents_counted"] == 0 and card["incidents_mrr"] is None
    # Noise is counted in every measured scenario, also those expecting nothing.
    assert card["incidents_irrelevant_after_floors"] == 1.0
    assert "documents_mrr" in scorecard(results)
    assert "documents_mrr" not in scorecard([_result("c", None)])


def test_markdown_and_comparison_include_the_retrieval_metrics():
    def run(run_id: str, mrr: float) -> dict:
        part = {**_level(mrr, 1.0), "ranked": [{"relevant": True, "survives": True}]}
        parts = {"documents": part, "sections": part, "incidents": _level(None)}
        result = _result("05-db-pool-exhaustion", parts)
        return {"run_id": run_id, "prompt_version": "rca_v2", "provider": "mock",
                "model": "mock", "schema_version": "1", "judge": False,
                "retrieval_settings": {"chunk_size_chars": 1200 if mrr == 1 else 800},
                "metrics": scorecard([result]),
                "scenarios": [{**vars(result), "status": "ok", "causes": []}]}  # fmt: skip

    old, new = run("1", 1.0), run("2", 0.5)
    new["comparison"] = compare(new, old)
    new["previous_metrics"] = old["metrics"]
    assert new["comparison"]["deltas"]["documents_mrr"] == -0.5
    assert new["comparison"]["config_changes"]["retrieval_settings"] == {
        "before": {"chunk_size_chars": 1200},
        "after": {"chunk_size_chars": 800},
    }
    text = markdown(new)
    assert "## Retrieval (OPS-45)" in text
    assert "| Documents: MRR | 0.50 | 1.00 | −0.50 |" in text
    assert "| 05-db-pool-exhaustion | `x` | 1* | – | – |" in text
    assert all(label in text for label, _ in RETRIEVAL_METRICS.values())


def test_in_section_matches_whole_headings_or_pages():
    chunk = KnowledgeChunk(
        section="SOP-NET-04: Renewing the TLS certificate > Checks > 3. Check the acquirer"
    )
    assert in_section(chunk, "Check the acquirer")
    assert in_section(chunk, "check the ACQUIRER")
    assert in_section(chunk, "Checks")
    assert not in_section(chunk, "Renew")  # only part of the title
    assert not in_section(chunk, "acquirer")
    assert in_section(KnowledgeChunk(page=2), "page 2")
    assert not in_section(KnowledgeChunk(page=12), "page 2")


# --- the ground truth ---------------------------------------------------------------------


def test_expected_incident_refs_must_look_like_incident_codes():
    data = SCENARIOS["05-db-pool-exhaustion"].ground_truth.model_dump()
    with pytest.raises(ValidationError):
        GroundTruth.model_validate({**data, "expected_incidents": ["10011"]})


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_expected_documents_and_incidents_exist_in_the_sample_data(name):
    """The ground truth names real sample files, real headings and real incidents."""
    scenario = SCENARIOS[name]
    truth = scenario.ground_truth
    files = {entry["file"]: DOCUMENTS_DIR / entry["file"] for entry in MANIFEST["documents"]}
    # OPS-90: or one of the scenario's own documents (documents/ in its folder).
    files |= {path.name: path for path in scenario.document_files}
    for expected in truth.expected_documents:
        assert expected.file in files, f"{name}: {expected.file} is not in the manifest"
        text = files[expected.file].read_text(encoding="utf-8", errors="ignore")
        headings = {
            re.sub(r"^\d+\.\s*", "", h.strip()).lower()
            for h in re.findall(r"^#{1,6}\s+(.+)$", text, flags=re.MULTILINE)
        }
        for section in expected.sections:
            assert section.lower().startswith("page ") or section.lower() in headings, (
                f"{name}: {expected.file} has no heading {section!r}"
            )
    refs = {incident["external_ref"] for incident in SAMPLE_INCIDENTS}
    for ref in truth.expected_incidents:
        assert ref in refs, f"{name}: {ref} is not a sample incident"
        assert ref != scenario.incident.external_ref


def test_the_ground_truth_covers_documents_and_incidents():
    with_documents = [s for s in SCENARIOS.values() if s.ground_truth.expected_documents]
    with_incidents = [s for s in SCENARIOS.values() if s.ground_truth.expected_incidents]
    assert len(with_documents) >= 3 and len(with_incidents) >= 10


# --- settings for one run -----------------------------------------------------------------


def forget_after_test(monkeypatch, name: str) -> None:
    """Unset `name` now, and make monkeypatch restore its current state afterwards
    (delenv alone records nothing for a variable that isn't set)."""
    monkeypatch.setenv(name, os.environ.get(name, ""))
    monkeypatch.delenv(name)


def test_cli_flags_override_retrieval_settings_for_the_run(monkeypatch):
    for name in ("CHUNK_SIZE_CHARS", "CHUNK_OVERLAP_CHARS"):
        forget_after_test(monkeypatch, name)
    try:
        args = runner.argparse.Namespace(chunk_size=800, chunk_overlap=150)
        assert runner.apply_overrides(args) == {
            "chunk_size_chars": 800,
            "chunk_overlap_chars": 150,
        }
        assert get_settings().chunk_size_chars == 800
        assert os.environ["CHUNK_OVERLAP_CHARS"] == "150"
        assert runner.retrieval_settings()["chunk_size_chars"] == 800
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert get_settings().chunk_size_chars == SETTINGS.chunk_size_chars


def test_an_invalid_override_is_refused(capsys, monkeypatch):
    for name in ("CHUNK_SIZE_CHARS", "CHUNK_OVERLAP_CHARS"):
        forget_after_test(monkeypatch, name)
    try:
        with pytest.raises(SystemExit):
            # The overlap may be at most half the chunk size.
            runner.main(["--chunk-size", "400", "--chunk-overlap", "300", "--no-save"])
        assert "invalid retrieval setting" in capsys.readouterr().err
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_settings_override_is_undone_after_the_block(monkeypatch):
    forget_after_test(monkeypatch, "SIMILAR_INCIDENTS_AUTO_EMBED")
    with runner.settings_override(runner.NO_AUTO_EMBED):
        assert get_settings().similar_incidents_auto_embed is False
    assert get_settings().similar_incidents_auto_embed is True


# --- the runner on the real pipeline (database) -------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_the_runner_measures_retrieval_with_the_guard(db_session):
    scenarios = [SCENARIOS[n] for n in ("05-db-pool-exhaustion", "11-downstream-timeout")]
    run = runner.run_scenarios(db_session, scenarios, "rca_v2", log=lambda _: None)
    pool, timeout = run["scenarios"]
    sample_refs = {incident["external_ref"] for incident in SAMPLE_INCIDENTS}

    documents = pool["retrieval"]["documents"]
    assert documents["expected"] == ["sop-payment-gateway-db-pool.md"]
    assert documents["mrr"] == 1.0 and documents["recall@3"] == 1.0
    assert documents["ranked"][0]["survives"] is True

    incidents = pool["retrieval"]["incidents"]
    # INC-10011 holds the planted answer: the guard leaves it out of the list and
    # out of the expectations, consistently.
    assert incidents["excluded_by_guard"] == ["INC-10011"]
    assert incidents["expected"] == ["INC-10025"]
    assert "INC-10011" not in [item["label"] for item in incidents["ranked"]]
    assert incidents["recall@3"] == 1.0

    # The incidents the runner creates never enter the evaluation index, so
    # scenario 05's incident is not a "similar incident" of scenario 11.
    for scenario in (pool, timeout):
        labels = [item["label"] for item in scenario["retrieval"]["incidents"]["ranked"]]
        assert set(labels) <= sample_refs
        assert not any("NOT_IN_CORPUS" in e["reason"] or "not part of the evaluation corpus"
                       in e["reason"] for e in scenario["knowledge_excluded"])  # fmt: skip
    sections = timeout["retrieval"]["sections"]
    assert sections["expected"] == ["sop-payment-gateway-db-pool.md § Check the acquirer"]
    assert sections["recall@3"] == 1.0

    metrics = run["metrics"]
    assert metrics["documents_counted"] == 2 and metrics["incidents_counted"] == 2
    assert run["retrieval_settings"]["chunk_size_chars"] == get_settings().chunk_size_chars


@pytest.mark.usefixtures("require_database")
def test_rca_v1_measures_no_retrieval(db_session):
    run = runner.run_scenarios(
        db_session, [SCENARIOS["12-queue-backlog"]], "rca_v1", log=lambda _: None
    )
    assert run["scenarios"][0]["retrieval"] is None
    assert run["retrieval_settings"] is None
    assert "documents_mrr" not in run["metrics"]


def test_the_corpus_can_use_the_configured_embedder():
    real = SETTINGS.model_copy(
        update={"embedding_provider": "openai_compatible", "embedding_base_url": "http://x/v1",
                "embedding_model": "nomic-embed-text", "embedding_model_version": "1.5"}
    )  # fmt: skip
    mock = corpus_settings(real)
    assert mock.embedding_provider == "mock" and mock.embedding_model_version == CORPUS_VERSION
    own = corpus_settings(real, configured_embedder=True)
    assert own.embedding_model == "nomic-embed-text"
    # Its own version: the evaluation never writes into the configuration you use.
    assert own.embedding_model_version == f"{CORPUS_VERSION}+1.5"
    assert own.embedding_fingerprint != real.embedding_fingerprint


# --- the corpus doesn't depend on the database's own copies (OPS-66) ------------------------

PINNED = ("05-db-pool-exhaustion", "11-downstream-timeout")


def _labels(scenario: dict, kind: str) -> list[str]:
    ranking = (scenario["retrieval"] or {}).get(kind) or {}
    return [item["label"] for item in ranking.get("ranked", [])]


def _scores(run: dict) -> dict:
    """Everything a run measures, without the timings (they always differ) and
    the mock's token counts: it counts 4 characters as a token, and evidence IDs
    hold row numbers, so a run whose IDs have one more digit (999 -> 1000) can
    count a few more tokens. Those are checked to be close instead."""
    varies = {
        "latency_ms_mean",
        "latency_ms_p50",
        "latency_ms_p95",
        "input_tokens",
        "output_tokens",
        "tokens_per_investigation",  # IIAPP-9: from the token counts above
        "estimated_cost_usd",
    }
    return {
        "metrics": {k: v for k, v in run["metrics"].items() if k not in varies},
        "rankings": [
            {kind: _labels(s, kind) for kind in ("documents", "sections", "incidents")}
            for s in run["scenarios"]
        ],
        "corpus": run["knowledge_corpus"],
    }


def _edit_the_sample_data_by_hand(session, upload_dir) -> None:
    """What a dev database looks like after some manual testing (what OPS-61 hit)."""
    SampleDataService(session).seed_incidents(
        load_sample_file(SETTINGS.sample_data_dir / "incidents" / "incidents.json")
    )
    toner = "Replaced the toner cartridge and restarted the print spooler."
    for ref in ("INC-10025", "INC-10011"):
        incident = session.scalars(select(Incident).where(Incident.external_ref == ref)).one()
        incident.status = IncidentStatus.RESOLVED
        incident.title = "Printer on floor 3 is out of toner"
        resolution = session.scalars(
            select(ValidatedResolution).where(ValidatedResolution.incident_id == incident.id)
        ).one_or_none()
        if resolution is None:  # INC-10025 has none in the sample file: add one
            session.add(
                ValidatedResolution(
                    incident_id=incident.id, text=toner, created_by="tester", updated_by="tester"
                )
            )
        else:
            resolution.text = toner
    expected_sop = DOCUMENTS_DIR / "sop-payment-gateway-db-pool.md"
    with expected_sop.open("rb") as source:
        DocumentService(session, upload_dir, SETTINGS.document_upload_max_bytes).upload(
            expected_sop.name, source, "Office coffee machine descaling", "other"
        )
    session.commit()


def _run_in_own_transaction(engine, prepare=None) -> dict:
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            if prepare:
                prepare(session)
            scenarios = [SCENARIOS[name] for name in PINNED]
            return runner.run_scenarios(session, scenarios, "rca_v2", log=lambda _: None)
        finally:
            session.close()
            transaction.rollback()


@pytest.mark.usefixtures("require_database")
def test_hand_edited_sample_data_doesnt_change_the_scores(db_engine, tmp_path):
    clean = _run_in_own_transaction(db_engine)
    edited = _run_in_own_transaction(
        db_engine, lambda session: _edit_the_sample_data_by_hand(session, tmp_path)
    )

    assert _scores(edited) == _scores(clean)
    for tokens in ("input_tokens", "output_tokens"):
        assert edited["metrics"][tokens] == pytest.approx(clean["metrics"][tokens], rel=0.02)
    assert clean["metrics"]["incidents_mrr"] == 1.0  # the case OPS-61 saw drop to 0.75
