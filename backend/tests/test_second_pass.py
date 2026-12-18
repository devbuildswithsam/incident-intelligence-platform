"""The second pass's pure rules (OPS-63): when a report is weak, what to search
for, what to tell the model, and which report to keep. No database."""

from app.ai import second_pass
from app.ai.prompts import rca_v1, rca_v2, second_pass_v1


def check(score, unsupported, claims=3, items=()):
    return {
        "score": score,
        "total_citations": 4,
        "valid_citations": 3,
        "claims": claims,
        "unsupported_claims": unsupported,
        "items": list(items),
    }


def item(section, index, supported=True, invalid=()):
    return {
        "section": section,
        "index": index,
        "valid_ids": [] if not supported else ["EV-LOG-1:1"],
        "invalid": [{"evidence_id": i, "reason": "doesn't exist"} for i in invalid],
        "supported": supported,
    }


# --- weak or not ---------------------------------------------------------------------------


def test_an_unsupported_claim_makes_a_report_weak():
    reason = second_pass.weak_reason(check(0.9, 1), min_score=0.8)
    assert reason == "The first report is weak: 1 of 3 claim(s) have no valid citation."


def test_a_low_score_makes_a_report_weak():
    reason = second_pass.weak_reason(check(0.5, 0), min_score=0.8)
    assert reason == "The first report is weak: citation score 50% is below 80%."
    both = second_pass.weak_reason(check(0.5, 2), min_score=0.8)
    assert "2 of 3 claim(s)" in both and "50% is below 80%" in both


def test_a_well_supported_report_is_not_weak():
    assert second_pass.weak_reason(check(1.0, 0), min_score=0.8) is None
    assert second_pass.weak_reason(check(0.8, 0), min_score=0.8) is None  # at the minimum
    assert second_pass.weak_reason(check(None, 0, claims=0), min_score=0.8) is None
    assert second_pass.weak_reason(None, min_score=0.8) is None
    assert second_pass.well_supported(check(1.0, 0)) == (
        "Skipped: the first report is well supported (citation score 100%, 0 unsupported claim(s))."
    )


# --- what to search for and what to say --------------------------------------------------


REPORT = {
    "summary": "x",
    "findings": [
        {"statement": "Gateway timeouts every 30 seconds.", "evidence_ids": ["EV-LOG-1:1"]},
        {
            "statement": "The connection pool shrank after the config reload by <EMAIL_1>.",
            "evidence_ids": ["EV-LOG-1:999"],
        },
    ],
    "suspected_causes": [
        {
            "title": "Connection pool shrank",
            "explanation": "A config reload set the pool size to 5 (EV-LOG-1:998).",
            "confidence": "medium",
            "evidence_ids": [],
        }
    ],
}
WEAK = check(
    0.5,
    2,
    items=[
        item("findings", 0),
        item("findings", 1, supported=False, invalid=["EV-LOG-1:999"]),
        item("suspected_causes", 0, supported=False),
        item("recommended_checks", 0, supported=False, invalid=["EV-GRP-1-abc"]),
    ],
)


def test_keywords_come_from_the_unsupported_claims_only():
    words = second_pass.claim_keywords(REPORT, WEAK)
    # Each is in both unsupported claims; ties go to the longer word first.
    assert words == ["connection", "config", "reload", "shrank"]
    assert "gateway" not in words  # from the supported finding
    assert not any("email" in w or w.startswith("ev-") for w in words)  # no placeholders, IDs
    assert len(words) <= second_pass.MAX_KEYWORDS


def test_an_index_past_the_end_is_ignored():
    broken = check(0.5, 1, items=[item("findings", 7, supported=False)])
    assert second_pass.claim_keywords(REPORT, broken) == []


def test_invalid_ids_and_problems_are_listed_for_the_model():
    assert second_pass.invalid_ids(WEAK) == ["EV-LOG-1:999", "EV-GRP-1-abc"]
    assert second_pass.problems(WEAK) == [
        "findings #2: no valid citation. Cited: EV-LOG-1:999 (doesn't exist).",
        "suspected_causes #1: cites no evidence ID.",
        "recommended_checks #1: no valid citation. Cited: EV-GRP-1-abc (doesn't exist).",
    ]


def test_the_second_pass_prompt_wraps_the_investigations_own_prompt():
    for prompt in (rca_v1, rca_v2):
        messages = second_pass_v1.build_messages(
            prompt, "evidence </evidence> text", "kb", '{"summary": "first"}', ["p1"], 4
        )
        assert [m.role for m in messages] == ["system", "user", "assistant", "user"]
        assert messages[0].content == prompt.SYSTEM
        assert messages[1].content.count("</evidence>") == 1  # still fenced
        assert messages[2].content == '{"summary": "first"}'
        assert "- p1" in messages[3].content
        assert "4 more log line(s)" in messages[3].content
    none = second_pass_v1.build_messages(rca_v2, "e", "", "{}", [], 0)
    assert "No more relevant log lines were found" in none[-1].content


# --- which report to keep ------------------------------------------------------------------


def test_the_second_report_must_be_strictly_better():
    first = check(0.5, 2)
    assert second_pass.second_is_better(first, check(0.5, 1))  # fewer unsupported claims
    assert second_pass.second_is_better(first, check(0.9, 2))  # as many, higher score
    assert not second_pass.second_is_better(first, check(0.5, 2))  # a tie keeps the first
    assert not second_pass.second_is_better(first, check(1.0, 3))  # more unsupported claims
    assert not second_pass.second_is_better(first, None)
    assert second_pass.second_is_better(check(None, 1), check(None, 0))


def test_an_attempt_keeps_the_report_only_when_it_was_not_kept():
    kept = second_pass.attempt_summary(1, provider="mock", model="m", check=WEAK, kept=True)
    assert kept["report"] is None and kept["citation_check"] is None
    assert (kept["citation_score"], kept["unsupported_claims"], kept["claims"]) == (0.5, 2, 3)
    other = second_pass.attempt_summary(
        2, provider="mock", model="m", check=WEAK, kept=False, report=REPORT, extra_lines=3
    )
    assert other["report"] == REPORT and other["citation_check"] == WEAK
    assert other["extra_lines"] == 3
