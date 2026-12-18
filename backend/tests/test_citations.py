"""Citation check (OPS-29): made-up, foreign and unseen evidence IDs are flagged."""

import json

import pytest

from app.ai.citations import NOT_IN_PACK, check_citations, describe
from app.ai.providers.base import StructuredRequest
from app.ai.rca_schema import RcaReport
from app.core.config import get_settings
from app.evidence.ids import find_evidence_ids
from tests.test_investigations import LOG, incident_with_logs, scripted, start  # noqa: F401
from tests.test_log_upload import (
    api,  # noqa: F401  (fixture)
    create_incident,
    upload,
    upload_dir,  # noqa: F401  (fixture)
)

PACK = {"EV-LOG-1:1", "EV-LOG-1:2", "EV-MRK-3"}
FAKE = "EV-LOG-999:1"
FOREIGN = "EV-GRP-9-0123456789ab"


def report(**sections) -> RcaReport:
    data = {"summary": "Checkout timeouts after the deployment."}
    data.update(sections)
    return RcaReport.model_validate(data)


def finding(*ids: str) -> dict:
    return {"statement": "Gateway timeouts started at 03:20.", "evidence_ids": list(ids)}


# --- unit tests -------------------------------------------------------------


def test_all_citations_in_the_pack():
    check = check_citations(report(findings=[finding("EV-LOG-1:1", "EV-MRK-3")]), PACK)
    assert check.score == 1.0
    assert (check.total_citations, check.valid_citations) == (2, 2)
    assert check.unsupported_claims == 0
    assert check.items[0].supported


def test_made_up_and_foreign_ids_are_invalid_and_lower_the_score():
    rca = report(findings=[finding("EV-LOG-1:1", FAKE), finding(FOREIGN)])

    check = check_citations(rca, PACK)

    first, second = check.items
    assert first.supported and first.valid_ids == ["EV-LOG-1:1"]
    assert [c.evidence_id for c in first.invalid] == [FAKE]
    assert not second.supported  # flagged, not removed
    assert second.invalid[0].reason == NOT_IN_PACK
    assert check.score == pytest.approx(1 / 3, abs=1e-4)
    assert check.unsupported_claims == 1
    assert describe(check) == "1 of 3 citations valid; 1 of 2 claims unsupported."


def test_claims_without_citations_are_unsupported():
    rca = report(
        timeline=[{"time": "2026-10-02T03:20:41Z", "description": "First timeout"}],
        suspected_causes=[
            {"title": "Gateway pool too small", "explanation": "Guess.", "confidence": "low"}
        ],
    )

    check = check_citations(rca, PACK)

    assert [(i.section, i.supported) for i in check.items] == [
        ("timeline", False),
        ("suspected_causes", False),
    ]
    assert check.score is None  # nothing was cited
    assert describe(check).startswith("No citations; 2 of 2 claims unsupported")


def test_recommended_checks_may_go_without_citations():
    rca = report(
        recommended_checks=[
            {"action": "Check the gateway dashboard."},
            {"action": "Compare with yesterday.", "evidence_ids": [FAKE]},
        ]
    )

    check = check_citations(rca, PACK)

    assert [i.supported for i in check.items] == [True, False]
    assert check.claims == 0 and check.unsupported_claims == 0
    assert "1 check(s) with only invalid citations" in describe(check)


def test_the_explainer_gives_the_reason_once_per_id():
    asked: list[str] = []

    def explain(evidence_id: str) -> str:
        asked.append(evidence_id)
        return "doesn't exist"

    rca = report(findings=[finding(FAKE), finding(FAKE, "EV-LOG-1:2")])
    check = check_citations(rca, PACK, explain)

    assert asked == [FAKE]
    assert check.items[0].invalid[0].reason == "doesn't exist"
    assert check.items[1].supported


# --- in the investigation job ------------------------------------------------


def evidence_ids_of(client, incident_id: int) -> list[str]:
    response = client.get(f"/api/incidents/{incident_id}/evidence-summary")
    return response.json()["evidence_ids"]


def test_the_job_flags_fake_and_foreign_ids(api, scripted, monkeypatch):  # noqa: F811
    # The first report as checked; its second pass is tested in test_second_pass_investigation.
    monkeypatch.setattr(get_settings(), "investigation_second_pass", False)
    other = create_incident(api, "Another incident")
    assert upload(api, other, "other.log", LOG).status_code == 201
    foreign = next(i for i in evidence_ids_of(api, other) if i.startswith("EV-LOG-"))
    incident_id = create_incident(api, "Checkout payments timing out")
    log = LOG + b"2026-10-02 03:20:44 INFO  Health check ok\n"
    file_id = upload(api, incident_id, "payments.log", log).json()["id"]
    shown = evidence_ids_of(api, incident_id)
    unseen = f"EV-LOG-{file_id}:4"  # a real line of this incident (INFO) not in the pack
    assert unseen not in shown

    def answer(request: StructuredRequest) -> str:
        pack = find_evidence_ids(request.messages[1].content)
        return json.dumps(
            {
                "summary": "Payment gateway timeouts.",
                "findings": [
                    {"statement": "Timeouts from the gateway.", "evidence_ids": [pack[0]]},
                    {"statement": "Made up.", "evidence_ids": ["EV-LOG-999999:1"]},
                    {"statement": "From elsewhere.", "evidence_ids": [foreign]},
                    {"statement": "Unseen line.", "evidence_ids": [unseen]},
                ],
            }
        )

    scripted(answer)
    body = start(api, incident_id).json()

    assert body["status"] == "succeeded", body["error"]
    rca = body["report"]
    assert rca["citation_score"] == 0.25
    check = rca["citation_check"]
    assert [i["supported"] for i in check["items"]] == [True, False, False, False]
    reasons = [i["invalid"][0]["reason"] for i in check["items"][1:]]
    assert reasons == [
        "doesn't exist",
        "belongs to another incident",
        "not in the evidence pack (the model wasn't shown it)",
    ]
    validate = next(s for s in body["steps"] if s["name"] == "validate")
    assert "1 of 4 citations valid; 3 of 4 claims unsupported." in validate["message"]
    # The claims are kept, not hidden.
    assert len(rca["content"]["findings"]) == 4


def test_the_mock_report_cites_only_the_pack(api):  # noqa: F811
    body = start(api, incident_with_logs(api)).json()
    assert body["report"]["citation_score"] == 1.0
    assert body["report"]["citation_check"]["unsupported_claims"] == 0
