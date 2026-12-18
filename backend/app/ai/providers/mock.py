"""The mock provider: answers instantly, offline, with a valid RCA report.

It's the default (LLM_PROVIDER=mock), so the app, the tests, CI and the
evaluation runner work without any key or network. It doesn't analyse
anything: it cites the first evidence IDs it finds in the prompt and says
plainly that it is a mock. Given reference material (rca_v2, OPS-42), it
also cites the passages and past incidents it was shown. Asked a knowledge
base question (OPS-40), it answers extractively: it quotes the start of the
first passages it was given, each with its citation. Tests can pass their own
`responder` to script any answer, including broken ones.
"""

import json
from collections.abc import Callable

from app.ai.providers.base import LLMResponse, StructuredRequest
from app.evidence.ids import find_evidence_ids

MOCK_MODEL = "mock-rca-1"
MOCK_KB_SOURCES = 3  # passages quoted in a knowledge base answer
MOCK_KB_QUOTE_CHARS = 280


def _quote(text: str) -> str:
    """The start of a passage on one line, cut at a word boundary."""
    flat = " ".join(text.split())
    if len(flat) <= MOCK_KB_QUOTE_CHARS:
        return flat
    return flat[:MOCK_KB_QUOTE_CHARS].rsplit(" ", 1)[0] + " ..."


def mock_kb_answer(request: StructuredRequest) -> str:
    """An extractive KbAnswer (as JSON text) quoting the first passages in the prompt."""
    # Imported here: the prompts package imports this one.
    from app.ai.prompts.kb_answer_v1 import SOURCE_BLOCK

    prompt = "\n".join(m.content for m in request.messages if m.role == "user")
    sources = list(SOURCE_BLOCK.finditer(prompt))[:MOCK_KB_SOURCES]
    if not sources:
        return json.dumps(
            {
                "answer": "Mock answer: no passages were given, so there is nothing to quote.",
                "evidence_ids": [],
                "insufficient_evidence": True,
            }
        )
    lines = [
        "Mock answer (no language model was called): the most relevant passages "
        "in the knowledge base say:"
    ]
    for source in sources:
        where = f", {source['where']}" if source["where"] else ""
        lines.append(f'- {source["document"]}{where}: "{_quote(source["text"])}" [{source["id"]}]')
    lines.append("Configure LLM_PROVIDER for a written answer.")
    return json.dumps(
        {
            "answer": "\n".join(lines),
            "evidence_ids": [source["id"] for source in sources],
            "insufficient_evidence": False,
        }
    )


def mock_rca_answer(request: StructuredRequest) -> str:
    """A valid RcaReport (as JSON text) citing evidence IDs from the user messages.

    Asked for an evaluation verdict (schema "match_verdict", OPS-35) it answers
    "not the same", so `--judge` runs offline too.
    """
    if request.schema_name == "match_verdict":
        return json.dumps({"same": False, "reason": "Mock judge: no language model was called."})
    if request.schema_name == "kb_answer":
        return mock_kb_answer(request)
    # Imported here: the prompts package imports this one.
    from app.ai.prompts.rca_v2 import REFERENCE_TAG

    prompt = "\n".join(m.content for m in request.messages if m.role == "user")
    # rca_v2: the log evidence comes before <knowledge>, the reference blocks inside it.
    evidence, _, knowledge = prompt.partition("<knowledge>")
    ids = find_evidence_ids(evidence)
    references = [match["id"] for match in REFERENCE_TAG.finditer(knowledge)][:3]
    report = {
        "summary": (
            f"Mock analysis: no language model was called. The evidence contains "
            f"{len(ids)} evidence IDs. Configure LLM_PROVIDER for a real analysis."
        ),
        "findings": [
            {
                "statement": f"Evidence {evidence_id} is part of the incident's evidence (mock).",
                "evidence_ids": [evidence_id],
            }
            for evidence_id in ids[:3]
        ],
        "suspected_causes": (
            [
                {
                    "title": "Mock suspected cause",
                    "explanation": "Placeholder from the mock provider. Not an analysis.",
                    "confidence": "low",
                    "evidence_ids": ids[:2],
                }
            ]
            if ids
            else []
        ),
        "missing_evidence": [
            {
                "description": "A real analysis by a language model.",
                "how_to_get": "Set LLM_PROVIDER, LLM_BASE_URL and LLM_MODEL in .env.",
            }
        ],
        "recommended_checks": [
            {"action": "Review the error groups and the timeline by hand.", "evidence_ids": ids[:1]}
        ],
    }
    # External tool results (OPS-71): only the block's own tags, inside <evidence>.
    from app.evidence.tool_context import TOOL_RESULT_TAG

    tools = [match["id"] for match in TOOL_RESULT_TAG.finditer(evidence)][:2]
    if tools:
        report["findings"].append(
            {
                "statement": "External tools returned data about the affected system (mock).",
                "evidence_ids": tools,
            }
        )
    if references:
        report["findings"].append(
            {
                "statement": "The knowledge base or past incidents have related material (mock).",
                "evidence_ids": references,
            }
        )
        report["recommended_checks"].append(
            {
                "action": "Read the related passages and past incidents (mock).",
                "evidence_ids": references,
            }
        )
    return json.dumps(report)


class MockProvider:
    def __init__(self, responder: Callable[[StructuredRequest], str] = mock_rca_answer) -> None:
        self._responder = responder
        self.requests: list[StructuredRequest] = []  # what was asked, for tests

    @property
    def name(self) -> str:
        return "mock"

    @property
    def model(self) -> str:
        return MOCK_MODEL

    def generate_structured(self, request: StructuredRequest) -> LLMResponse:
        self.requests.append(request)
        text = self._responder(request)
        prompt_chars = sum(len(m.content) for m in request.messages)
        # About 4 characters per token, like real tokenizers on English text.
        return LLMResponse(
            text=text,
            model=MOCK_MODEL,
            input_tokens=prompt_chars // 4,
            output_tokens=len(text) // 4,
        )
