"""Citation check for an RCA report (OPS-29, ADR 0008 section 3).

The schema already made sure each cited ID is *well-formed*. This module
checks that each ID is *in the evidence pack* the model was shown: the IDs in
the redacted evidence summary of this investigation. An ID the model made up,
copied from another incident, or guessed (a real log line it never saw) is
not valid support.

A claim (timeline item, finding, suspected cause) with no valid citation is
marked **unsupported**. It isn't removed: engineers should see what the AI
said, with a warning that nothing backs it.

Recommended checks may cite IDs but don't have to, so a check without any
citation isn't flagged; one with only invalid IDs is.

The score is the share of citations that are valid (1.0 = all of them).
Each item counts its distinct IDs once. No citations at all gives None.

`split_citations` is the core rule (an ID counts only if it is in the pack
the model was shown). Knowledge base answers (OPS-40) use it directly.
"""

from collections.abc import Callable, Iterable
from typing import Any

from pydantic import BaseModel

from app.ai.rca_schema import RcaReport

# Sections whose items must cite evidence, and the one where it's optional.
CLAIM_SECTIONS = ("timeline", "findings", "suspected_causes")
OPTIONAL_SECTIONS = ("recommended_checks",)

NOT_IN_PACK = "not in the evidence pack"


class InvalidCitation(BaseModel):
    evidence_id: str
    reason: str


class ItemCheck(BaseModel):
    section: str
    index: int  # position in that section of the report
    valid_ids: list[str]
    invalid: list[InvalidCitation]
    supported: bool


class CitationCheck(BaseModel):
    score: float | None  # valid citations / all citations; None if nothing was cited
    total_citations: int
    valid_citations: int
    claims: int  # items that must be supported
    unsupported_claims: int
    items: list[ItemCheck]

    def unsupported(self) -> list[ItemCheck]:
        return [item for item in self.items if not item.supported]


def split_citations(
    cited: Iterable[str], pack_ids: Iterable[str], reason: Callable[[str], str] | None = None
) -> tuple[list[str], list[InvalidCitation]]:
    """(valid IDs, invalid IDs with a reason), each in the cited order, without repeats."""
    pack = set(pack_ids)
    unique = list(dict.fromkeys(cited))
    valid = [i for i in unique if i in pack]
    invalid = [
        InvalidCitation(evidence_id=i, reason=reason(i) if reason else NOT_IN_PACK)
        for i in unique
        if i not in pack
    ]
    return valid, invalid


def check_citations(
    report: RcaReport,
    pack_ids: Iterable[str],
    explain: Callable[[str], str] | None = None,
) -> CitationCheck:
    """Check every cited ID against the evidence pack.

    `explain(evidence_id)` may say why an ID outside the pack is invalid
    ("doesn't exist", "belongs to incident 9", ...). Without it the reason is
    "not in the evidence pack".
    """
    pack = set(pack_ids)
    reasons: dict[str, str] = {}

    def reason(evidence_id: str) -> str:
        if evidence_id not in reasons:
            reasons[evidence_id] = explain(evidence_id) if explain else NOT_IN_PACK
        return reasons[evidence_id]

    items: list[ItemCheck] = []
    for section in (*CLAIM_SECTIONS, *OPTIONAL_SECTIONS):
        for index, item in enumerate(getattr(report, section)):
            cited = list(item.evidence_ids)  # already de-duplicated by the schema
            valid, invalid = split_citations(cited, pack, reason)
            required = section in CLAIM_SECTIONS
            supported = bool(valid) if (required or cited) else True
            items.append(
                ItemCheck(
                    section=section,
                    index=index,
                    valid_ids=valid,
                    invalid=invalid,
                    supported=supported,
                )
            )

    total = sum(len(i.valid_ids) + len(i.invalid) for i in items)
    valid_count = sum(len(i.valid_ids) for i in items)
    claims = [i for i in items if i.section in CLAIM_SECTIONS]
    return CitationCheck(
        score=round(valid_count / total, 4) if total else None,
        total_citations=total,
        valid_citations=valid_count,
        claims=len(claims),
        unsupported_claims=sum(1 for i in claims if not i.supported),
        items=items,
    )


def describe(check: CitationCheck) -> str:
    """One line for the job step: '5 of 6 citations valid; 1 of 4 claims unsupported.'"""
    if check.total_citations == 0:
        cited = "No citations"
    else:
        cited = f"{check.valid_citations} of {check.total_citations} citations valid"
    flagged = [i for i in check.items if not i.supported and i.section in OPTIONAL_SECTIONS]
    extra = f", {len(flagged)} check(s) with only invalid citations" if flagged else ""
    return f"{cited}; {check.unsupported_claims} of {check.claims} claims unsupported{extra}."


def as_json(check: CitationCheck) -> dict[str, Any]:
    return check.model_dump(mode="json")
