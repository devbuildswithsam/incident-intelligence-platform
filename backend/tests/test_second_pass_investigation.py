"""A weak report gets exactly one second pass (OPS-63, ADR 0014).

Jobs run inline (conftest). The model is the offline mock, scripted per test:
the first answer cites a log line the model wasn't shown, so the report is
weak; what the second answer does depends on the test.
"""

import json
import re

import pytest
from sqlalchemy import select

from app.ai.providers import StructuredRequest
from app.ai.providers.base import LLMUnavailable
from app.ai.providers.mock import mock_rca_answer
from app.core.config import get_settings
from app.models.llm_call import LlmCall
from app.models.root_cause import RootCause
from app.services.second_pass_service import HEADER
from tests.test_investigations import scripted, start  # noqa: F401  (fixture)
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.usefixtures("require_database")

# Ten gateway timeouts (one error group: only a few samples reach the summary)
# and an INFO line about the pool that no error group holds.
LOG = b"".join(
    b"2026-10-02 03:2%d:41 ERROR PaymentGateway timeout after 30000ms user=jane.roe@example.com\n"
    % n
    for n in range(10)
) + (
    b"2026-10-02 03:19:00 INFO  ConfigWatcher reloaded: connection pool size 50 -> 5 "
    b"(changed by jane.roe@example.com)\n"
)
POOL_LINE = 11  # the INFO line's line number


def weak_answer(file_id: int):
    """A report whose cause cites a real line the model wasn't shown."""

    def answer(request: StructuredRequest) -> str:
        report = json.loads(mock_rca_answer(request))
        report["suspected_causes"] = [
            {
                "title": "Connection pool shrank after a config reload",
                "explanation": "The pool size was reduced from 50 to 5 by a config reload.",
                "confidence": "medium",
                "evidence_ids": [f"EV-LOG-{file_id}:{POOL_LINE}"],
            }
        ]
        return json.dumps(report)

    return answer


def incident_with_pool_log(api) -> tuple[int, int]:  # noqa: F811
    incident_id = create_incident(api, "Checkout payments timing out")
    response = upload(api, incident_id, "payments.log", LOG)
    assert response.status_code == 201
    return incident_id, response.json()["id"]


def statuses(body: dict) -> dict[str, str]:
    return {s["name"]: s["status"] for s in body["steps"]}


def message(body: dict, name: str) -> str:
    return next(s["message"] for s in body["steps"] if s["name"] == name)


def test_a_weak_report_gets_exactly_one_second_pass(api, db_session, scripted):  # noqa: F811
    incident_id, file_id = incident_with_pool_log(api)
    pool_id = f"EV-LOG-{file_id}:{POOL_LINE}"
    seen = {}

    def second(request: StructuredRequest) -> str:
        seen["request"] = request
        return mock_rca_answer(request)  # cites lines it was shown: well supported

    provider = scripted(weak_answer(file_id), second)

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    steps = statuses(body)
    assert steps["refine_retrieve"] == steps["refine_analyse"] == "succeeded"
    assert message(body, "refine_retrieve").startswith(
        "The first report is weak: 1 of 4 claim(s) have no valid citation."
    )
    assert "1 of them behind IDs the model cited but wasn't shown" in message(
        body, "refine_retrieve"
    )
    assert message(body, "refine_analyse").endswith("Kept the second report.")

    # Exactly two model calls: the first analysis and one second pass.
    assert len(provider.requests) == 2
    purposes = [c.purpose for c in db_session.scalars(select(LlmCall).order_by(LlmCall.id))]
    assert purposes == ["rca", "rca_second_pass"]
    call = db_session.scalars(select(LlmCall).where(LlmCall.purpose == "rca_second_pass")).one()
    assert call.prompt_version == "rca_v2+second_pass_v1"

    # The second request: first answer, the problem, and the line now in the evidence.
    messages = seen["request"].messages
    assert [m.role for m in messages] == ["system", "user", "assistant", "user"]
    assert "Connection pool shrank" in messages[2].content
    assert f"{pool_id} (not in the evidence pack" in messages[3].content
    evidence = messages[1].content
    assert HEADER in evidence and f"[{pool_id}]" in evidence
    # Redacted, with the same placeholder as the summary uses for the same person.
    assert "jane.roe@example.com" not in "\n".join(m.content for m in messages)
    placeholders = set(re.findall(r"<EMAIL_\d+>", evidence))
    assert placeholders == {"<EMAIL_1>"}

    # Both attempts are recorded; the kept one is the report.
    first, second_attempt = body["attempts"]
    assert (first["number"], first["kept"], first["unsupported_claims"]) == (1, False, 1)
    assert first["report"]["suspected_causes"][0]["title"].startswith("Connection pool")
    assert first["citation_check"]["unsupported_claims"] == 1
    assert (second_attempt["kept"], second_attempt["unsupported_claims"]) == (True, 0)
    assert second_attempt["report"] is None  # it's `report`
    assert second_attempt["extra_lines"] >= 1
    assert body["report"]["citation_check"]["unsupported_claims"] == 0
    assert body["report"]["content"]["suspected_causes"][0]["title"] == "Mock suspected cause"
    # Root causes come from the kept report only, still "suspected".
    causes = db_session.scalars(select(RootCause)).all()
    assert [c.title for c in causes] == ["Mock suspected cause"]
    assert {c.status.value for c in causes} == {"suspected"}


def test_a_second_report_that_isnt_better_is_not_kept(api, db_session, scripted):  # noqa: F811
    incident_id, file_id = incident_with_pool_log(api)
    pool_id = f"EV-LOG-{file_id}:{POOL_LINE}"

    def still_weak(request: StructuredRequest) -> str:
        report = json.loads(weak_answer(file_id)(request))
        report["suspected_causes"][0]["evidence_ids"] = ["EV-LOG-999999:1"]  # doesn't exist
        report["findings"].append({"statement": "Invented.", "evidence_ids": ["EV-MRK-999999"]})
        return json.dumps(report)

    scripted(weak_answer(file_id), still_weak)

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert "Kept the first report" in message(body, "refine_analyse")
    first, second_attempt = body["attempts"]
    assert first["kept"] and first["report"] is None
    assert not second_attempt["kept"] and second_attempt["report"]["findings"][-1]["statement"] == (
        "Invented."
    )
    report = body["report"]
    assert report["content"]["suspected_causes"][0]["evidence_ids"] == [pool_id]
    assert report["citation_check"]["unsupported_claims"] == 1  # still flagged clearly
    causes = db_session.scalars(select(RootCause)).all()
    assert [c.title for c in causes] == ["Connection pool shrank after a config reload"]


def test_a_well_supported_report_has_no_second_pass(api, db_session, scripted):  # noqa: F811
    provider = scripted()  # the mock cites only what it was shown
    incident_id, _ = incident_with_pool_log(api)

    body = start(api, incident_id).json()

    steps = statuses(body)
    assert steps["refine_retrieve"] == steps["refine_analyse"] == "skipped"
    assert message(body, "refine_retrieve").startswith(
        "Skipped: the first report is well supported (citation score 100%"
    )
    assert message(body, "refine_analyse") == message(body, "refine_retrieve")
    assert len(provider.requests) == 1
    assert body["attempts"] is None


def test_the_second_pass_can_be_turned_off(api, scripted, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "investigation_second_pass", False)
    incident_id, file_id = incident_with_pool_log(api)
    provider = scripted(weak_answer(file_id))

    body = start(api, incident_id).json()

    assert statuses(body)["refine_retrieve"] == "skipped"
    assert "INVESTIGATION_SECOND_PASS=false" in message(body, "refine_retrieve")
    assert len(provider.requests) == 1
    assert body["report"]["citation_check"]["unsupported_claims"] == 1


def test_a_low_citation_score_alone_triggers_it(api, scripted, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "investigation_second_pass_min_citation_score", 1.0)
    incident_id, _ = incident_with_pool_log(api)

    def one_bad_check(request: StructuredRequest) -> str:
        report = json.loads(mock_rca_answer(request))
        report["recommended_checks"][0]["evidence_ids"].append("EV-MRK-999999")
        return json.dumps(report)

    provider = scripted(one_bad_check)  # the second answer: the plain mock

    body = start(api, incident_id).json()

    assert body["report"]["citation_check"]["unsupported_claims"] == 0
    assert "citation score" in message(body, "refine_retrieve")
    assert len(provider.requests) == 2
    assert body["attempts"][1]["kept"] is True


def test_a_failed_second_call_keeps_the_first_report(api, scripted):  # noqa: F811
    incident_id, file_id = incident_with_pool_log(api)

    def unavailable(request: StructuredRequest) -> str:
        raise LLMUnavailable("connection refused")

    scripted(weak_answer(file_id), unavailable)

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert statuses(body)["refine_analyse"] == "succeeded"
    assert "Second analysis failed (the model call failed: connection refused)" in message(
        body, "refine_analyse"
    )
    first, second_attempt = body["attempts"]
    assert first["kept"] and not second_attempt["kept"]
    assert second_attempt["error"].startswith("the model call failed")
    assert body["report"]["citation_check"]["unsupported_claims"] == 1


def test_an_invalid_second_answer_keeps_the_first_report(api, db_session, scripted):  # noqa: F811
    incident_id, file_id = incident_with_pool_log(api)
    scripted(weak_answer(file_id), "not json at all")

    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    assert "the answer was not a valid report" in body["attempts"][1]["error"]
    # No repair call for the second pass: the cost stays capped at one extra call.
    purposes = [c.purpose for c in db_session.scalars(select(LlmCall).order_by(LlmCall.id))]
    assert purposes == ["rca", "rca_second_pass"]
