"""What a guardrail did, as the API shows it (IIAPP-8, ADR 0028)."""

from typing import Literal

from pydantic import BaseModel


class GuardrailEntry(BaseModel):
    """One thing a guardrail removed, and why."""

    rule: str  # e.g. "override_instructions", "unredacted_email"
    reason: str  # in plain words, e.g. "tells the AI to ignore its instructions"
    excerpt: str  # the removed text, shortened (from redacted text; empty for output)
    source: str  # where: "logs", "knowledge", "tool_results", "report", "answer"
    action: Literal["neutralised", "redacted"]
