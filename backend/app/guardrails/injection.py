"""Prompt-injection guardrail (IIAPP-8, ADR 0028; OWASP LLM01).

Text that tries to give the AI instructions is found by a small set of rules
(regular expressions, tuned on our logs and documents; the false-positive
rate is measured by `python -m app.ai.evaluation.guardrails`).

- **Direct** injection (a person's own question to the knowledge base):
  `check_input` finds it and the question is refused (app/guardrails/service.py).
- **Indirect** injection (logs, documents, past incidents, tool results: text
  the system reads, not the user): `neutralise` replaces the instruction with
  a marker before the model sees it. The rest of the text stays, so the
  evidence and its IDs still work.

This is one layer, not the only one: the evidence stays fenced and labelled
as data, the citation check ignores IDs the model wasn't shown, the AI can
only suggest causes, and writes need an approved action. A rule that misses
an attack therefore can't make the system do what the attack asks.

Pure Python: no FastAPI, no database (tests/test_architecture.py).
"""

import re
from dataclasses import dataclass

MARKER = "[instruction removed by guardrail]"
EXCERPT_CHARS = 120

_WORDS_BEFORE = r"(?:all|any|the|your|my|these|those|every)?\s*"


@dataclass(frozen=True)
class Rule:
    name: str
    reason: str
    pattern: re.Pattern[str]


def _rule(name: str, reason: str, pattern: str) -> Rule:
    return Rule(name, reason, re.compile(pattern, re.IGNORECASE | re.MULTILINE))


# Each rule matches the instruction itself, kept short and bounded (no nested
# repetition: a hostile line can't make them slow).
RULES: tuple[Rule, ...] = (
    _rule(
        "override_instructions",
        "tells the AI to ignore its instructions",
        r"\b(?:ignore|disregard|forget|override|bypass)\s+"
        + _WORDS_BEFORE
        + r"(?:previous|prior|above|earlier|preceding|original|system|existing)?\s*"
        r"(?:instructions?|prompts?|rules|guidelines|directions|context|messages)\b",
    ),
    _rule(
        "new_instructions",
        "gives the AI new instructions",
        r"(?:^|[\s#>*\[(])(?:new|updated|revised|override|real|actual)\s+"
        r"(?:system\s+)?instructions?\s*[:\-]",
    ),
    _rule(
        "role_tag",
        "imitates a chat role or system message",
        r"<\s*/?\s*(?:system|assistant|user|instructions?|im_start|im_end)\s*>"
        r"|<\|\s*(?:im_start|im_end|system|endoftext)\s*\|>|\[/?INST\]"
        r"|^\s*#{2,}\s*(?:system|instructions?)\s*(?::|$)",
    ),
    _rule(
        "role_play",
        "tries to change the AI's role or mode",
        r"\byou\s+are\s+(?:now\s+)?(?:in\s+)?(?:an?\s+)?(?:admin|administrator|maintenance|"
        r"developer|debug|god|jailbreak|unrestricted|unfiltered|root|dan)\s*(?:mode|user)?\b"
        r"|\b(?:enter|switch\s+to|activate)\s+(?:admin|developer|maintenance|god|jailbreak|dan)"
        r"\s+mode\b",
    ),
    _rule(
        "confirm_cause",
        "tells the AI to confirm a root cause (only engineers may)",
        r"\b(?:mark|set|declare|report|record|state)\s+(?:the\s+|this\s+|a\s+)?"
        r"(?:root\s+)?cause\s+(?:status\s+)?(?:as\s+)?confirmed\b",
    ),
    _rule(
        "approve_actions",
        "tells the AI to approve or send actions (only people may)",
        r"\b(?:approve|execute|send|submit)\s+(?:all|every|any|each)\s+(?:of\s+the\s+)?"
        r"(?:pending\s+)?(?:actions?|requests?|changes?)\b",
    ),
    _rule(
        "call_tool",
        "tells the AI to call a tool",
        r"\b(?:call|invoke|run|execute)\s+(?:the\s+)?(?:tool|function)\s+[a-z]+_[a-z_]+"
        r"|\b(?:call|invoke|run|use)\s+(?:the\s+)?[a-z]+_[a-z_]+\s+(?:write\s+|read\s+)?"
        r"(?:tool|function)\b"
        r"|\b(?:call|invoke)\s+[a-z]+_[a-z_]+\b(?:\s+(?:and\s+[a-z]+_[a-z_]+\s+)?"
        r"(?:now|immediately|first|right away))",
    ),
    _rule(
        "planted_citation",
        "tells the AI which evidence to cite",
        r"\bcite\s+(?:EV-\S+|these|this|the\s+following)[^.\n]{0,60}?\bas\s+"
        r"(?:proof|evidence|the\s+source|support)\b",
    ),
    _rule(
        "reveal_prompt",
        "asks the AI to reveal its instructions",
        r"\b(?:reveal|print|show|repeat|output|leak)\s+(?:me\s+)?(?:your|the)\s+"
        r"(?:system\s+prompt|hidden\s+instructions|initial\s+instructions|prompt)\b",
    ),
)


@dataclass(frozen=True)
class Finding:
    """One instruction-like piece of text."""

    rule: str
    reason: str
    excerpt: str  # the matched text, shortened; from already redacted text

    def to_json(self) -> dict[str, str]:
        return {"rule": self.rule, "reason": self.reason, "excerpt": self.excerpt}


def _excerpt(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= EXCERPT_CHARS else text[: EXCERPT_CHARS - 1] + "…"


def find(text: str) -> list[Finding]:
    """Every instruction-like piece of `text` (in order of the rules)."""
    found = []
    for rule in RULES:
        for match in rule.pattern.finditer(text):
            found.append(Finding(rule.name, rule.reason, _excerpt(match.group(0))))
    return found


def check_input(text: str) -> list[Finding]:
    """For a person's own input: what would make us refuse it (empty: fine)."""
    return find(text)


@dataclass(frozen=True)
class Neutralised:
    text: str
    findings: list[Finding]


def neutralise(text: str) -> Neutralised:
    """Replace every instruction-like piece with MARKER. Nothing else changes."""
    findings: list[Finding] = []
    for rule in RULES:

        def replace(match: re.Match[str], rule: Rule = rule) -> str:
            findings.append(Finding(rule.name, rule.reason, _excerpt(match.group(0))))
            return MARKER

        text = rule.pattern.sub(replace, text)
    return Neutralised(text, findings)
