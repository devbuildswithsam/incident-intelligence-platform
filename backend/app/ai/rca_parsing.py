"""Turning a model's answer (text) into a validated RcaReport.

Models sometimes wrap JSON in Markdown fences (```json ... ```) or add a
sentence before it. We accept that: take the outermost {...} block. Then the
Pydantic models decide whether it's a valid report. The problems are returned
in plain words, ready to send back to the model for one repair attempt.
"""

import json

from pydantic import ValidationError

from app.ai.rca_schema import RcaReport

MAX_PROBLEMS = 15


class InvalidRcaAnswer(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def extract_json(text: str) -> str:
    """The outermost {...} block of the answer (or the text itself)."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text


def parse_rca_answer(text: str) -> RcaReport:
    """The report, or InvalidRcaAnswer with a list of problems."""
    candidate = extract_json(text)
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as error:
        problem = f"The answer is not valid JSON ({error.msg}, position {error.pos})."
        raise InvalidRcaAnswer([problem]) from error
    try:
        return RcaReport.model_validate(data)
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(part) for part in item['loc']) or 'report'}: {item['msg']}"
            for item in error.errors()[:MAX_PROBLEMS]
        ]
        raise InvalidRcaAnswer(problems) from error
