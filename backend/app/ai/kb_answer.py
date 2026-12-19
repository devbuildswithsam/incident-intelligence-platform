"""The answer format for knowledge base questions (OPS-40), and how to read it.

The model answers with one JSON object:

    {
      "answer": "Raise the pool size ... [EV-DOC-1#c5]",
      "evidence_ids": ["EV-DOC-1#c5"],
      "insufficient_evidence": false
    }

Like the RCA report (ADR 0008), the schema only checks the *shape*: an ID
must be well-formed. Whether each ID was one of the passages the model was
shown is checked afterwards (`split_citations`, app/ai/citations.py).
"""

import json
from typing import ClassVar

from pydantic import Field, ValidationError

from app.ai.rca_parsing import MAX_PROBLEMS, extract_json
from app.ai.rca_schema import EvidenceIds, Text, _Strict
from app.evidence.ids import find_evidence_ids


class KbAnswer(_Strict):
    schema_name: ClassVar[str] = "kb_answer"  # run name in traces; the mock answers by it

    answer: Text(4000)
    evidence_ids: EvidenceIds = []
    insufficient_evidence: bool = Field(
        default=False, description="True when the passages don't answer the question."
    )

    def cited_ids(self) -> list[str]:
        """Every ID cited, in "evidence_ids" or inline in the answer, without repeats."""
        return list(dict.fromkeys([*self.evidence_ids, *find_evidence_ids(self.answer)]))


class InvalidKbAnswer(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def parse_kb_answer(text: str) -> KbAnswer:
    """The answer, or InvalidKbAnswer with a list of problems in plain words."""
    try:
        data = json.loads(extract_json(text))
    except json.JSONDecodeError as error:
        problem = f"The answer is not valid JSON ({error.msg}, position {error.pos})."
        raise InvalidKbAnswer([problem]) from error
    try:
        return KbAnswer.model_validate(data)
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(part) for part in item['loc']) or 'answer'}: {item['msg']}"
            for item in error.errors()[:MAX_PROBLEMS]
        ]
        raise InvalidKbAnswer(problems) from error
