"""Tests for the RCA report format (OPS-25, ADR 0008). No database needed."""

import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.ai.rca_schema import MAX_IDS_PER_ITEM, RCA_SCHEMA_VERSION, RcaReport

GROUP = "EV-GRP-7-3f2a9c01b4de"

# A complete, valid answer, as an LLM would send it (fictional data).
VALID = {
    "summary": "Card payments failed between 10:02 and 10:28 because the payment API timed out.",
    "timeline": [
        {
            "time": "2026-10-02T09:58:00Z",
            "description": "payment-gateway v2.4 deployed",
            "evidence_ids": ["EV-MRK-5"],
        },
        {
            "time": "2026-10-02T10:02:00+00:00",
            "description": "First timeout",
            "evidence_ids": ["EV-LOG-12:118"],
        },
    ],
    "findings": [
        {
            "statement": "412 timeouts calling the card processor between 10:05 and 10:28.",
            "evidence_ids": [GROUP, "EV-LOG-12:118", "EV-LOG-12:245"],
        }
    ],
    "suspected_causes": [
        {
            "title": "Slow downstream payment API",
            "explanation": "Timeouts started 4 minutes after the deployment and stopped later.",
            "confidence": "medium",
            "evidence_ids": [GROUP, "EV-MRK-5"],
        }
    ],
    "missing_evidence": [
        {
            "description": "Latency of the payment API during the window",
            "how_to_get": "API gateway metrics",
        }
    ],
    "recommended_checks": [
        {
            "action": "Review the 09:58 deployment",
            "reason": "The errors started soon after it.",
            "evidence_ids": ["EV-MRK-5"],
        }
    ],
}


def report(**changes) -> RcaReport:
    data = deepcopy(VALID)
    data.update(changes)
    return RcaReport.model_validate(data)


def errors_of(data: dict) -> list[str]:
    with pytest.raises(ValidationError) as caught:
        RcaReport.model_validate(data)
    return [".".join(str(part) for part in error["loc"]) for error in caught.value.errors()]


# --- Valid reports -----------------------------------------------------------------------


def test_a_complete_report_is_valid():
    parsed = report()

    assert parsed.suspected_causes[0].status == "suspected"  # set even when not sent
    assert parsed.timeline[1].time.utcoffset() is not None
    assert parsed.missing_evidence[0].how_to_get == "API gateway metrics"


def test_the_report_can_be_read_from_json_text():
    parsed = RcaReport.model_validate_json(json.dumps(VALID))

    assert parsed == report()


def test_only_the_summary_is_required():
    parsed = RcaReport.model_validate({"summary": "Not enough evidence yet."})

    assert parsed.findings == [] and parsed.suspected_causes == []
    assert parsed.cited_evidence_ids() == []


def test_cited_ids_are_collected_once_in_first_seen_order():
    assert report().cited_evidence_ids() == ["EV-MRK-5", "EV-LOG-12:118", GROUP, "EV-LOG-12:245"]


def test_repeated_ids_in_one_item_are_dropped_and_spaces_trimmed():
    finding = {"statement": "x", "evidence_ids": [" EV-MRK-5 ", "EV-MRK-5", "EV-LOG-1:2"]}

    parsed = report(findings=[finding])

    assert parsed.findings[0].evidence_ids == ["EV-MRK-5", "EV-LOG-1:2"]


def test_claims_without_citations_are_allowed_here():
    """They are flagged as unsupported later (OPS-29), not rejected."""
    parsed = report(findings=[{"statement": "Something without evidence"}])

    assert parsed.findings[0].evidence_ids == []


def test_texts_are_trimmed_and_blank_optional_texts_become_none():
    parsed = report(
        summary="  Payments failed.  ",
        missing_evidence=[{"description": "DB metrics", "how_to_get": "   "}],
    )

    assert parsed.summary == "Payments failed."
    assert parsed.missing_evidence[0].how_to_get is None


def test_the_schema_version_is_set():
    assert RCA_SCHEMA_VERSION == "1"


# --- Invalid reports ---------------------------------------------------------------------


def test_the_ai_cannot_confirm_a_root_cause():
    data = deepcopy(VALID)
    data["suspected_causes"][0]["status"] = "confirmed"

    assert errors_of(data) == ["suspected_causes.0.status"]


@pytest.mark.parametrize(
    "bad_id",
    ["EV-LOG-12", "EV-LOG-0:1", "ev-mrk-5", "EV-GRP-7-XYZ", "EV-DOC-1", "see EV-MRK-5", ""],
)
def test_malformed_evidence_ids_are_rejected(bad_id):
    data = deepcopy(VALID)
    data["findings"][0]["evidence_ids"] = [bad_id]

    assert errors_of(data) == ["findings.0.evidence_ids.0"]


def test_missing_required_fields_are_rejected():
    data = deepcopy(VALID)
    del data["summary"]
    del data["suspected_causes"][0]["confidence"]

    assert errors_of(data) == ["summary", "suspected_causes.0.confidence"]


def test_unknown_fields_are_rejected():
    data = deepcopy(VALID)
    data["root_cause"] = "The AI invented a field"
    data["findings"][0]["severity"] = "high"

    assert sorted(errors_of(data)) == ["findings.0.severity", "root_cause"]


def test_wrong_values_are_rejected():
    data = deepcopy(VALID)
    data["suspected_causes"][0]["confidence"] = "certain"
    data["timeline"][0]["time"] = "2026-10-02T09:58:00"  # no time zone
    data["summary"] = "   "

    assert sorted(errors_of(data)) == [
        "summary",
        "suspected_causes.0.confidence",
        "timeline.0.time",
    ]


def test_lengths_are_limited():
    data = deepcopy(VALID)
    data["suspected_causes"][0]["title"] = "x" * 201
    data["findings"][0]["evidence_ids"] = [f"EV-MRK-{n}" for n in range(1, MAX_IDS_PER_ITEM + 2)]
    assert errors_of(data) == ["findings.0.evidence_ids", "suspected_causes.0.title"]

    # A list that's too long fails as a whole (its items aren't checked then).
    data = deepcopy(VALID)
    data["suspected_causes"] = data["suspected_causes"] * 11
    assert errors_of(data) == ["suspected_causes"]
