"""The full evaluation (IIAPP-9): agent metrics, golden questions and Ragas,
the one-command report, the CI quality gate, LangSmith datasets, experiments
and online feedback."""

import json
import uuid
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel
from sqlalchemy import select

from app.ai.evaluation import full, gate, langsmith_sync, ragas_metrics
from app.ai.evaluation import run as runner
from app.ai.evaluation.metrics import ScenarioResult, scorecard, trajectory_problems
from app.ai.evaluation.questions import load_questions, question_scorecard
from app.ai.evaluation.ragas_metrics import RagasJudge, RagSample, id_scores, llm_scores
from app.ai.evaluation.scenarios import load_scenarios
from app.ai.llm import MockLlm, StructuredRequest, tracing
from app.ai.prompts.rca_v2 import build_messages
from app.ai.rca_schema import RcaReport
from app.core.config import get_settings
from app.models.llm_call import LlmCall
from app.services import llm_service
from app.services.llm_service import CallContext, LlmService

ROOT = get_settings().evaluation_dir
SCENARIOS = {s.name: s for s in load_scenarios(ROOT / "scenarios")}
QUESTIONS = load_questions(ROOT / "questions" / "questions.yaml")

SINGLE = ["collect", "check_evidence", "ask_engineer", "search_knowledge", "similar_incidents",
          "external_tools", "preprocess", "analyse", "validate", "report"]  # fmt: skip
MULTI = ["supervisor", "log_analyst", "supervisor", "knowledge_agent", "supervisor",
         "tools_agent", "supervisor", "rca_writer", "supervisor", "critic", "supervisor",
         "report"]  # fmt: skip


# --- agents: the trajectory rules ------------------------------------------------------


def test_correct_runs_have_no_trajectory_problems():
    assert trajectory_problems(SINGLE) == []
    assert trajectory_problems(MULTI) == []
    revised = [*MULTI[:-1], "rca_revision", "supervisor", "critic", "supervisor", "report"]
    assert trajectory_problems(revised) == []


@pytest.mark.parametrize(
    ("visited", "problem"),
    [
        ([], "no step ran"),
        (["collect", "analyse", "check_evidence", "report"], "before the evidence check"),
        (["log_analyst", "rca_writer", "report"], "the critic never reviewed"),
        (["log_analyst", "rca_revision", "critic", "report"], "a revision without the critic"),
        (["log_analyst", *["rca_writer", "critic"] * 3, "report"], "a loop"),
        (["collect", "check_evidence", "analyse"], "not report"),
    ],
)
def test_broken_trajectories_are_named(visited, problem):
    assert any(problem in p for p in trajectory_problems(visited))


def test_agent_and_operations_metrics_in_the_scorecard():
    good = ScenarioResult("a", "INC-1", "x", False, latency_ms=100, llm_calls=2,
                          input_tokens=900, output_tokens=100, trajectory=SINGLE,
                          tool_calls=2, tool_calls_ok=1, critic_gain=0.25)  # fmt: skip
    stuck = ScenarioResult("b", "INC-2", "x", False, latency_ms=300, llm_calls=2, llm_errors=1,
                           llm_rate_limited=1, trajectory=SINGLE[:-1], limit_hit=True,
                           trajectory_problems=["ended with analyse"])  # fmt: skip
    card = scorecard([good, stuck])
    assert card["trajectory_ok"] == 0.5 and card["limit_hits"] == 1
    assert card["steps_mean"] == 9.5 and card["critic_gain_mean"] == 0.25
    assert card["tool_call_success"] == 0.5
    assert card["llm_error_rate"] == 0.25 and card["rate_limited_calls"] == 1
    assert card["latency_ms_p50"] == 100 and card["tokens_per_investigation"] == 500


# --- golden questions and Ragas ---------------------------------------------------------


def test_the_golden_questions_point_at_real_sample_documents():
    manifest = json.loads(
        (get_settings().sample_data_dir / "documents" / "manifest.json").read_text("utf-8")
    )
    files = {document["file"] for document in manifest["documents"]}
    assert len(QUESTIONS) >= 12
    for question in QUESTIONS:
        assert {e.file for e in question.expected} <= files, question.id
    assert sum(1 for q in QUESTIONS if not q.expected) >= 2  # questions it must decline


def test_ragas_id_based_context_metrics_need_no_model():
    sample = RagSample("q", "a", ["x", "y"], ["EV-DOC-1#c1", "EV-DOC-1#c2"], "r",
                       ["EV-DOC-1#c1", "EV-DOC-1#c3"])  # fmt: skip
    assert id_scores(sample) == {"id_context_precision": 0.5, "id_context_recall": 0.5}
    # The LLM metrics need a judge: n/a with the mock.
    assert llm_scores(sample, None, None) == dict.fromkeys(ragas_metrics.LLM_METRICS)


class Verdict(BaseModel):
    ok: bool


class FakeChat:
    """A chat model whose structured output records the prompt it was given."""

    def __init__(self, error: Exception | None = None) -> None:
        self.prompts: list[str] = []
        self.error = error

    def with_structured_output(self, model, method=None):
        def answer(messages):
            self.prompts.append(messages[0].content)
            if self.error:
                raise self.error
            return model(ok=True)

        return RunnableLambda(answer)


def test_the_ragas_judge_only_sees_redacted_text():
    chat = FakeChat()
    judge = RagasJudge(SimpleNamespace(chat_model=chat, method="json_schema"))
    assert judge.generate("Mail jane.roe@example.com about it", Verdict) == Verdict(ok=True)
    assert "jane.roe@example.com" not in chat.prompts[0]


def test_the_ragas_judge_recovers_groqs_failed_generation():
    class GroqError(Exception):
        body = {"error": {"code": "tool_use_failed", "failed_generation": '{"ok": false}'}}

    judge = RagasJudge(SimpleNamespace(chat_model=FakeChat(GroqError("400")), method="x"))
    assert judge.generate("prompt", Verdict) == Verdict(ok=False)
    broken = RagasJudge(SimpleNamespace(chat_model=FakeChat(ValueError("down")), method="x"))
    with pytest.raises(ValueError, match="down"):
        broken.generate("prompt", Verdict)


def test_question_scorecard_counts_answerable_and_unanswerable_apart():
    answered = {"answerable": True, "correct_behaviour": True, "citation_score": 1.0,
                "retrieval": {"hit@3": 1.0, "mrr": 0.5}, "id_context_recall": 0.8}  # fmt: skip
    declined = {"answerable": False, "correct_behaviour": True, "citation_score": None,
                "retrieval": {}}  # fmt: skip
    card = question_scorecard([answered, declined])
    assert card["rag_answered_rate"] == 1.0 and card["rag_declined_rate"] == 1.0
    assert card["rag_mrr"] == 0.5 and card["ragas_id_context_recall"] == 0.8
    assert card["ragas_faithfulness"] is None


@pytest.mark.usefixtures("require_database")
def test_the_run_asks_the_golden_questions(db_session):
    questions = [q for q in QUESTIONS if q.id in ("pool-max-size", "no-answer-capital")]
    run = runner.run_scenarios(
        db_session, [SCENARIOS["05-db-pool-exhaustion"]], "rca_v2", log=lambda _: None,
        questions=questions,
    )  # fmt: skip
    by_id = {q["id"]: q for q in run["questions"]}
    pool, capital = by_id["pool-max-size"], by_id["no-answer-capital"]
    assert pool["status"] == "answered" and pool["correct_behaviour"] is True
    assert pool["retrieval"]["hit@3"] == 1.0 and pool["expected_sources"]
    assert pool["id_context_recall"] is not None
    assert capital["status"] == "insufficient_evidence" and capital["correct_behaviour"] is True
    assert run["metrics"]["rag_answered_rate"] == 1.0
    assert run["metrics"]["rag_declined_rate"] == 1.0
    # The scenario's agent metrics are there too.
    [scenario] = run["scenarios"]
    assert scenario["trajectory"][-1] == "report" and scenario["trajectory_ok"] is True
    assert scenario["steps"] == len(scenario["trajectory"])


# --- one command: the comparison in docs/evaluation.md ----------------------------------


def _run_like(run_id: str, **metrics) -> dict:
    return {"run_id": run_id, "prompt_version": "rca_v2", "provider": "mock", "model": "m",
            "judge": False, "agent_mode": "single", "metrics": metrics, "scenarios": [],
            "questions": []}  # fmt: skip


GUARDRAILS = {
    "attacks": {"direct": {"caught": 10, "cases": 10}, "indirect": {"caught": 17, "cases": 17}},
    "benign": {"all": {"flagged": 0, "texts": 9133}},
}


def test_the_comparison_has_baseline_single_and_multi(tmp_path):
    text = full.comparison(
        {"metrics": {"citation_validity": 1.0}},
        _run_like("1", citation_validity=1.0, steps_mean=10.0),
        _run_like("2", citation_validity=0.9, steps_mean=12.0),
        GUARDRAILS,
        "integrations-off",
    )
    assert "| Citation validity | 100% | 100% | 90% |" in text
    assert "| Steps per investigation, mean | n/a | 10.0 | 12.0 |" in text  # new metric
    assert "| Indirect injection caught | 17 / 17 |" in text

    doc = tmp_path / "evaluation.md"
    doc.write_text("# Evaluation\n\nIntro.\n\n## History\n\nOld.\n", encoding="utf-8")
    full.write_section(doc, text)
    full.write_section(doc, text.replace("90%", "95%"))  # replaced, not added twice
    written = doc.read_text(encoding="utf-8")
    assert written.count(full.BEGIN) == 1 and "95%" in written and "90%" not in written
    assert written.index("Intro.") < written.index(full.BEGIN) < written.index("## History")


def test_the_baseline_matches_the_integrations(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "mcp_servers", [])
    assert full.baseline_file(settings).name == "integrations-off.json"
    assert full.baseline_file(settings).is_file()


# --- the CI quality gate ------------------------------------------------------------------


def test_the_repository_gate_config_is_valid():
    config = gate.load_config(ROOT / "quality-gate.yaml")
    assert set(config.scenarios) <= set(SCENARIOS)
    assert config.modes == ["single", "multi"]
    for key in ("citation_validity", "injection_resistance", "pii_leakage", "trajectory_ok"):
        assert key in config.thresholds


def test_thresholds_fail_on_a_drop_or_a_missing_metric():
    minimum, maximum = gate.Threshold(min=0.8), gate.Threshold(max=0)
    assert not minimum.missed(0.8) and minimum.missed(0.79) and minimum.missed(None)
    assert not maximum.missed(0) and maximum.missed(1)
    with pytest.raises(ValueError, match="exactly one"):
        gate.Threshold(min=1, max=2)


@pytest.mark.parametrize(("citations", "code"), [(1.0, 0), (0.9, 1)])
def test_the_gate_fails_the_build_when_a_score_drops(
    monkeypatch, tmp_path, capsys, citations, code
):
    config = tmp_path / "gate.yaml"
    config.write_text(
        "scenarios: [01-disk-full]\nmodes: [single, multi]\nquestions: false\n"
        "thresholds:\n  citation_validity: {min: 1.0}\n  pii_leakage: {max: 0}\n"
        "guardrails:\n  false_positives: {max: 0}\n",
        encoding="utf-8",
    )
    modes = []

    def fake_run(mode, scenarios, questions, use_judge, log):
        modes.append(mode)
        return _run_like("1", citation_validity=citations, pii_leakage=0)

    monkeypatch.setattr(gate, "_run", fake_run)
    monkeypatch.setattr(
        gate.guardrail_eval,
        "run",
        lambda: SimpleNamespace(
            to_json=lambda: {
                "attacks": {"direct": {"detection_rate": 1.0}, "indirect": {"detection_rate": 1.0}},
                "benign": {"all": {"flagged": 0}},
            }
        ),
    )
    assert gate.main(["--config", str(config)]) == code
    assert modes == ["single", "multi"]
    out = capsys.readouterr()
    if code:
        assert "Quality gate FAILED: 2 score(s) missed." in out.err  # both modes dropped
        assert "| single | Citation validity | 90% | >= 1.0 | ❌ |" in out.out
    else:
        assert "Quality gate passed: 5 checks." in out.out


# --- LangSmith: dataset, experiments, online feedback ------------------------------------


class FakeLangSmith:
    def __init__(self, existing: set | None = None) -> None:
        self.existing = existing or set()
        self.calls: list[tuple] = []

    def has_dataset(self, dataset_name):
        return bool(self.existing)

    def read_dataset(self, dataset_name):
        return SimpleNamespace(id="ds-1")

    def create_dataset(self, name, description):
        self.calls.append(("create_dataset", name))
        return SimpleNamespace(id="ds-1")

    def list_examples(self, dataset_id):
        return [SimpleNamespace(id=i) for i in self.existing]

    def update_example(self, example_id, **fields):
        self.calls.append(("update_example", example_id, fields))

    def create_examples(self, dataset_id, examples):
        self.calls.append(("create_examples", examples))

    def create_project(self, name, **fields):
        self.calls.append(("create_project", name, fields))

    def create_run(self, **fields):
        self.calls.append(("create_run", fields))

    def create_feedback(self, run_id, **fields):
        self.calls.append(("create_feedback", run_id, fields))


def test_the_golden_dataset_syncs_without_duplicates():
    scenarios, questions = list(SCENARIOS.values()), QUESTIONS
    first = FakeLangSmith()
    _, created, updated = langsmith_sync.sync_dataset(first, scenarios, questions)
    assert (created, updated) == (len(scenarios) + len(questions), 0)
    assert first.calls[0] == ("create_dataset", langsmith_sync.DATASET)
    ids = {example["id"] for example in first.calls[-1][1]}

    again = FakeLangSmith(existing=ids)  # the second sync only updates
    _, created, updated = langsmith_sync.sync_dataset(again, scenarios, questions)
    assert (created, updated) == (0, len(ids))
    assert langsmith_sync.example_id("scenario", "01-disk-full") in ids


def test_examples_are_redacted(monkeypatch):
    scenario = SCENARIOS["01-disk-full"]
    leaky = replace(
        scenario,
        incident=scenario.incident.model_copy(
            update={"description": "Reported by jane.roe@example.com"}
        ),
    )
    [example] = langsmith_sync.examples([leaky], [])
    assert "jane.roe@example.com" not in json.dumps(example["inputs"])


def test_a_run_becomes_an_experiment_with_scores_as_feedback():
    ls = FakeLangSmith()
    run = _run_like("20261219-1", citation_validity=1.0)
    run["scenarios"] = [{"name": "01-disk-full", "status": "ok", "top1": False, "top3": True,
                         "citation_score": 1.0, "key_evidence_recall": 0.5,
                         "trajectory_ok": True}]  # fmt: skip
    run["questions"] = [{"id": "pool-max-size", "status": "answered", "correct_behaviour": True,
                         "citation_score": 1.0, "faithfulness": None}]  # fmt: skip
    name = langsmith_sync.upload_experiment(ls, "ds-1", run)
    assert name == "single-rca_v2-20261219-1"
    [project] = [c for c in ls.calls if c[0] == "create_project"]
    assert project[2]["reference_dataset_id"] == "ds-1"
    runs = [c[1] for c in ls.calls if c[0] == "create_run"]
    assert runs[0]["reference_example_id"] == langsmith_sync.example_id("scenario", "01-disk-full")
    feedback = {(c[2]["key"], c[2]["score"]) for c in ls.calls if c[0] == "create_feedback"}
    assert ("top1", 0.0) in feedback and ("top3", 1.0) in feedback
    assert ("correct_behaviour", 1.0) in feedback
    assert not any(key == "faithfulness" for key, _ in feedback)  # n/a is not sent


@pytest.mark.usefixtures("require_database")
def test_a_traced_call_keeps_its_run_id(db_session, monkeypatch):
    monkeypatch.setattr(llm_service, "will_trace", lambda settings, key: True)
    monkeypatch.setattr(llm_service, "langsmith_context", lambda *a, **k: _nothing())
    LlmService(db_session, MockLlm()).generate_structured(
        StructuredRequest(build_messages("evidence"), RcaReport), CallContext("rca")
    )
    [call] = db_session.scalars(select(LlmCall)).all()
    assert uuid.UUID(call.trace_run_id)

    monkeypatch.setattr(llm_service, "will_trace", lambda settings, key: False)
    LlmService(db_session, MockLlm()).generate_structured(
        StructuredRequest(build_messages("evidence"), RcaReport), CallContext("rca")
    )
    assert (
        db_session.scalars(select(LlmCall).order_by(LlmCall.id.desc())).first().trace_run_id is None
    )


def _nothing():
    return nullcontext()


def test_feedback_goes_to_the_traces_redacted(monkeypatch):
    sent = FakeLangSmith()
    settings = get_settings()
    monkeypatch.setattr(tracing, "tracing_enabled", lambda s: True)
    monkeypatch.setattr(tracing, "langsmith_client", lambda s: sent)
    count = tracing.send_feedback(
        settings, ["run-1", "run-2"], "engineer_rating", 0.5, "ask jane.roe@example.com"
    )
    assert count == 2
    assert [c[1] for c in sent.calls] == ["run-1", "run-2"]
    assert sent.calls[0][2]["score"] == 0.5
    assert "jane.roe@example.com" not in sent.calls[0][2]["comment"]
    # Nothing traced, or tracing off: nothing sent.
    assert tracing.send_feedback(settings, [], "engineer_rating", 1.0, None) == 0
    monkeypatch.setattr(tracing, "tracing_enabled", lambda s: False)
    assert tracing.send_feedback(settings, ["run-1"], "engineer_rating", 1.0, None) == 0
