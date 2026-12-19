"""Output guardrail (IIAPP-8, ADR 0028; OWASP LLM02): no unredacted data in
what a model answers.

The model only ever sees redacted text, so its answer should hold only
placeholders such as <EMAIL_1>. If an answer still contains something the
redactor recognises (an email, a card number, a key …), for example because a
hosted model invented or recalled it, it is redacted before it is saved or
shown, and the guardrail reports what it found.

Pure Python: no FastAPI, no database.
"""

from dataclasses import dataclass, field
from typing import Any

from app.preprocessing.redaction import Redactor


@dataclass
class OutputCheck:
    value: Any  # the answer, redacted
    found: dict[str, int] = field(default_factory=dict)  # {"email": 1}

    @property
    def clean(self) -> bool:
        return not self.found


def check_output(value: Any) -> OutputCheck:
    """Redact anything sensitive left in a model's answer (a JSON-like value)."""
    redactor = Redactor.from_settings()
    cleaned = redactor.redact_value(value)
    return OutputCheck(cleaned, dict(redactor.totals))
