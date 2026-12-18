"""The second pass for a weak report (OPS-63, ADR 0014): the pure rules.

After the citation check, a report is **weak** when a claim has no valid
citation, or when the share of valid citations is below
INVESTIGATION_SECOND_PASS_MIN_CITATION_SCORE. A weak report gets exactly
one second pass (two job steps, `refine_retrieve` and `refine_analyse`):

1. more targeted evidence: the real log lines behind IDs the model cited
   but wasn't shown, and log lines that contain the distinctive words of the
   unsupported claims (searched in this incident's logs, redacted);
2. one more model call, showing the model its first answer and what was
   wrong with it (`problems`), with the extra lines added to the evidence;
3. the better of the two reports is kept (`second_is_better`), and both
   attempts are recorded.

No loop: there is never a third attempt, whatever the second one looks like.
This module only decides and describes; the job does the work. No FastAPI,
no database.
"""

import re
from typing import Any

from app.ai.citations import CLAIM_SECTIONS

# The text of an item that the keyword search uses, per report section.
TEXT_FIELDS = {
    "timeline": ("description",),
    "findings": ("statement",),
    "suspected_causes": ("title", "explanation"),
    "recommended_checks": ("action",),
}
MAX_KEYWORDS = 6
MIN_KEYWORD_LENGTH = 5
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]*[A-Za-z0-9]")
# Words that say nothing about *this* incident, so searching the logs for
# them finds noise. Lower case.
_STOPWORD_TEXT = """
    about above after again against because before being below between could
    during error errors every failed failing failure first further incident
    issue likely might other caused causes their there these those through
    under until where which while would should service services system
    systems request requests response suspected evidence happened started
    shows show showed seems which within without logs log lines line value
    values problem problems possible probably application server servers
"""
STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def weak_reason(check: dict[str, Any] | None, min_score: float) -> str | None:
    """Why the first report is weak (one sentence), or None if it's well supported."""
    if not check:
        return None
    unsupported = check.get("unsupported_claims", 0)
    score = check.get("score")
    reasons = []
    if unsupported:
        reasons.append(f"{unsupported} of {check.get('claims', 0)} claim(s) have no valid citation")
    if score is not None and score < min_score:
        reasons.append(f"citation score {score:.0%} is below {min_score:.0%}")
    if not reasons:
        return None
    return "The first report is weak: " + " and ".join(reasons) + "."


def well_supported(check: dict[str, Any] | None) -> str:
    """The skip message for a report that needs no second pass."""
    if not check or check.get("score") is None:
        return "Skipped: the first report is well supported."
    return (
        f"Skipped: the first report is well supported (citation score "
        f"{check['score']:.0%}, {check.get('unsupported_claims', 0)} unsupported claim(s))."
    )


def _unsupported_items(check: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in check.get("items", []) if not item.get("supported", True)]


def invalid_ids(check: dict[str, Any]) -> list[str]:
    """Every ID the model cited that wasn't in the pack, in order, once each."""
    found: dict[str, None] = {}
    for item in check.get("items", []):
        for invalid in item.get("invalid", []):
            found[invalid["evidence_id"]] = None
    return list(found)


def claim_keywords(report: dict[str, Any], check: dict[str, Any]) -> list[str]:
    """The distinctive words of the unsupported claims, most frequent first.

    The claims come from the model, which only saw redacted evidence, so
    they hold no secrets; placeholders like <EMAIL_1> are left out anyway.
    """
    counts: dict[str, int] = {}
    for item in _unsupported_items(check):
        section = report.get(item["section"], [])
        if item["index"] >= len(section):
            continue
        entry = section[item["index"]]
        text = " ".join(str(entry.get(name) or "") for name in TEXT_FIELDS[item["section"]])
        text = re.sub(r"<[A-Z_]+_\d+>", " ", text)  # redaction placeholders
        text = re.sub(r"\bEV-[A-Z]+-[\w:#.-]+", " ", text)  # evidence IDs
        for word in _WORD.findall(text):
            lower = word.lower()
            if len(lower) < MIN_KEYWORD_LENGTH or lower in STOPWORDS or lower.isdigit():
                continue
            counts[lower] = counts.get(lower, 0) + 1
    ranked = sorted(counts, key=lambda word: (-counts[word], -len(word), word))
    return ranked[:MAX_KEYWORDS]


def problems(check: dict[str, Any]) -> list[str]:
    """What was wrong with the first answer, one line per item, for the model."""
    lines = []
    for item in _unsupported_items(check):
        where = f"{item['section']} #{item['index'] + 1}"
        if item.get("invalid"):
            listed = "; ".join(
                f"{invalid['evidence_id']} ({invalid['reason']})" for invalid in item["invalid"]
            )
            lines.append(f"{where}: no valid citation. Cited: {listed}.")
        elif item["section"] in CLAIM_SECTIONS:
            lines.append(f"{where}: cites no evidence ID.")
    return lines


def _rank(check: dict[str, Any] | None) -> tuple[int, float]:
    if not check:
        return (10**6, 0.0)
    return (check.get("unsupported_claims", 0), -(check.get("score") or 0.0))


def second_is_better(first: dict[str, Any] | None, second: dict[str, Any] | None) -> bool:
    """Keep the second report only if it is strictly better supported:
    fewer unsupported claims, or as many and a higher citation score."""
    return _rank(second) < _rank(first)


def attempt_summary(
    number: int,
    *,
    provider: str | None,
    model: str | None,
    check: dict[str, Any] | None,
    kept: bool,
    report: dict[str, Any] | None = None,
    extra_lines: int | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """One entry of `investigations.attempts`."""
    return {
        "number": number,
        "provider": provider,
        "model": model,
        "citation_score": check.get("score") if check else None,
        "claims": check.get("claims") if check else None,
        "unsupported_claims": check.get("unsupported_claims") if check else None,
        "kept": kept,
        "extra_lines": extra_lines,
        "error": error,
        # The report that wasn't kept, so an engineer can still read it.
        "report": report,
        "citation_check": check if report is not None else None,
    }
