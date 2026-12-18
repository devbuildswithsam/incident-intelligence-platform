"""The incident profile: the short text that represents an incident in the
similar-incidents index (OPS-41, ADR 0011 section 9).

    build_incident_profile(IncidentProfileFacts(...), redactor)  ->  IncidentProfile

A pure function: the same facts always give the same text, so its hash only
changes when something that matters changed (then the incident is embedded
again). It holds what an engineer would compare two incidents by:

    Payment gateway timeouts during evening peak
    System: Payment gateway (application)
    Card payments timed out for about 8% of transactions ...
    Top errors:
    - Payment request <*> timed out after <*> ms (payment-gateway)
    Confirmed root cause: Database connection pool exhausted. The pool of 20 ...
    Validated resolution: Increased the connection pool from 20 to 50 ...

Left out on purpose: the INC- code, status, priority and dates. They say
nothing about *what* went wrong, and with a keyword-level embedder (the mock)
they would make unrelated incidents look alike.

**What is embedded** is not this text but its `embedding_text`: the same
content without the labels ("System:", "Confirmed root cause:", ...) and
without filler words ("the", "was"), lowercase, in order. Measured on the 15
sample incidents with the mock embedder, labels and filler words made
every pair look alike (unrelated incidents scored up to 0.35, and incidents
with a resolution clustered just because they share the labels); without
them the POS timeout incident's best match is the past payment gateway
timeout incident. Real embedding models read such keyword text well too.

Only an engineer-**confirmed** root cause is included (a suspected one may be
wrong), and only the **validated** resolution. Every part is redacted (with
one Redactor, so the same e-mail gets the same placeholder) and then clipped,
in that order (OPS-57: a value cut in half before redaction may no longer be
recognised), so the profile is always one small chunk.
"""

import hashlib
from collections import Counter
from dataclasses import dataclass, field

from app.ai.embeddings.keywords import keyword_text
from app.preprocessing.redaction import Redactor, drop_partial_placeholder

# Bump when the text below (or the embedded form of it) changes shape: every
# incident is then embedded again.
PROFILE_VERSION = "incident-profile-v1"

MAX_DESCRIPTION = 1500
MAX_TEMPLATES = 5
MAX_TEMPLATE = 200
MAX_ROOT_CAUSE = 600
MAX_RESOLUTION = 800
SUMMARY_CHARS = 240  # the resolution summary shown in search results


@dataclass(frozen=True)
class ErrorTemplateFact:
    template: str
    service: str | None = None


@dataclass(frozen=True)
class IncidentProfileFacts:
    title: str
    affected_system: str
    category: str
    description: str = ""
    top_errors: list[ErrorTemplateFact] = field(default_factory=list)  # by rank, best first
    root_cause_title: str | None = None  # confirmed only
    root_cause_description: str | None = None
    resolution: str | None = None  # validated only


@dataclass(frozen=True)
class IncidentProfile:
    text: str  # redacted, readable; what is stored and shown
    embedding_text: str  # the same content without labels or filler words: what is embedded
    content_hash: str  # sha256 of the profile version, the text and the embedded text
    redactions: dict[str, int]


def clip(text: str, limit: int) -> str:
    """Whitespace squeezed, cut at a word boundary with "…" when too long.

    Clip text only **after** redacting it (OPS-57). A text without spaces is
    cut mid-word, but never inside a placeholder ("<EMAIL_")."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = drop_partial_placeholder(text[: limit - 1].rsplit(" ", 1)[0])
    return cut.rstrip(" ,.;:") + "…"


def profile_hash(text: str, embedding_text: str) -> str:
    """Changes when the stored text or the embedded text changes."""
    payload = "\n\n".join((PROFILE_VERSION, text, embedding_text))
    return hashlib.sha256(payload.encode()).hexdigest()


def build_incident_profile(
    facts: IncidentProfileFacts, redactor: Redactor | None = None
) -> IncidentProfile:
    redactor = redactor or Redactor.from_settings()
    # Two versions of the same content: `lines` with labels (stored, shown),
    # `parts` without them (embedded).
    lines: list[str] = []
    parts: list[str] = []
    counts: Counter[str] = Counter()

    def clean(text: str, limit: int | None = None) -> str:
        """Redact first, then clip (OPS-57)."""
        result = redactor.redact(text)
        counts.update(result.counts)
        return clip(result.text, limit) if limit else result.text

    def add(label: str, content: str) -> None:
        lines.append(f"{label}{content}")
        parts.append(content)

    add("", clean(facts.title, 200))
    add("System: ", f"{clean(facts.affected_system, 200)} ({facts.category})")
    if facts.description.strip():
        add("", clean(facts.description, MAX_DESCRIPTION))
    if facts.top_errors:
        lines.append("Top errors:")
        for error in facts.top_errors[:MAX_TEMPLATES]:
            service = f" ({clean(error.service)})" if error.service else ""
            add("- ", f"{clean(error.template, MAX_TEMPLATE)}{service}")
    if facts.root_cause_title:
        cause = facts.root_cause_title.strip()
        if facts.root_cause_description and facts.root_cause_description.strip():
            cause = f"{cause.rstrip('.')}. {facts.root_cause_description.strip()}"
        add("Confirmed root cause: ", clean(cause, MAX_ROOT_CAUSE))
    if facts.resolution and facts.resolution.strip():
        add("Validated resolution: ", clean(facts.resolution, MAX_RESOLUTION))

    # Every part is already redacted. One more pass over the joined text
    # catches a value split over two lines (placeholders are never redacted again).
    redacted = redactor.redact("\n".join(lines))
    counts.update(redacted.counts)
    # The same redactor: the same value gets the same placeholder in both.
    embedded = keyword_text(redactor.redact("\n".join(parts)).text)
    return IncidentProfile(
        text=redacted.text,
        embedding_text=embedded,
        content_hash=profile_hash(redacted.text, embedded),
        redactions=dict(counts),
    )
