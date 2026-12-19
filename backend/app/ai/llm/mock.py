"""The mock chat model: answers instantly, offline, in the right format (LLM_PROVIDER=mock).

It's the default, so the app, the tests, CI and the evaluation work without any key or
network. It is a real LangChain chat model (`BaseChatModel`), so it goes through exactly
the same code path as Groq, Gemini or Ollama: structured output, retries, tracing.

It doesn't analyse anything. For an RCA report it cites the first evidence IDs it finds
in the prompt (and, given reference material, the passages and past incidents it was
shown) and says plainly that it is a mock. For a knowledge base question it answers
extractively, quoting the start of the first passages with their citations. As the
evaluation judge it answers "not the same". Tests pass their own `responder` to script
any answer, including broken ones.
"""

import json
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, ConfigDict, Field

from app.ai.llm.request import StructuredRequest
from app.evidence.ids import find_evidence_ids

MOCK_MODEL = "mock-rca-1"
MOCK_KB_SOURCES = 3  # passages quoted in a knowledge base answer
MOCK_KB_QUOTE_CHARS = 280

Responder = Callable[[StructuredRequest], str]


def _user_text(request: StructuredRequest) -> str:
    return "\n".join(m.text for m in request.messages if m.type == "human")


def _quote(text: str) -> str:
    """The start of a passage on one line, cut at a word boundary."""
    flat = " ".join(text.split())
    if len(flat) <= MOCK_KB_QUOTE_CHARS:
        return flat
    return flat[:MOCK_KB_QUOTE_CHARS].rsplit(" ", 1)[0] + " ..."


def mock_kb_answer(request: StructuredRequest) -> str:
    """An extractive KbAnswer (as JSON text) quoting the first passages in the prompt."""
    # Imported here: the prompts package imports this module's package.
    from app.ai.prompts.kb_answer_v1 import SOURCE_BLOCK

    sources = list(SOURCE_BLOCK.finditer(_user_text(request)))[:MOCK_KB_SOURCES]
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
    """The default responder: an answer for whichever schema was asked for, as JSON text.

    A valid RcaReport citing evidence IDs from the user messages; for a knowledge
    question a KbAnswer (mock_kb_answer); for an evaluation verdict "not the same",
    so `--judge` runs offline too.
    """
    if request.name == "match_verdict":
        return json.dumps({"same": False, "reason": "Mock judge: no language model was called."})
    if request.name == "kb_answer":
        return mock_kb_answer(request)
    # Imported here: the prompts package imports this module's package.
    from app.ai.prompts.rca_v2 import REFERENCE_TAG
    from app.evidence.tool_context import TOOL_RESULT_TAG

    # rca_v2: the log evidence comes before <knowledge>, the reference blocks inside it.
    evidence, _, knowledge = _user_text(request).partition("<knowledge>")
    ids = find_evidence_ids(evidence)
    references = [match["id"] for match in REFERENCE_TAG.finditer(knowledge)][:3]
    report: dict[str, Any] = {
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
                "how_to_get": "Set LLM_PROVIDER and LLM_MODEL (and the provider's key) in .env.",
            }
        ],
        "recommended_checks": [
            {"action": "Review the error groups and the timeline by hand.", "evidence_ids": ids[:1]}
        ],
    }
    # External tool results (OPS-71): only the block's own tags, inside <evidence>.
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


class MockChatModel(BaseChatModel):
    """A LangChain chat model that answers with `responder(request)`, offline.

    `requests` keeps every request it was asked, for tests.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    responder: Responder = mock_rca_answer
    requests: list[StructuredRequest] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "mock"

    def _answer(self, messages: Sequence[BaseMessage], schema: type[BaseModel] | None) -> AIMessage:
        request = StructuredRequest(messages=list(messages), schema=schema)
        self.requests.append(request)
        text = self.responder(request)
        prompt_chars = sum(len(m.text) for m in messages)
        # About 4 characters per token, like real tokenizers on English text.
        return AIMessage(
            content=text,
            response_metadata={"model_name": MOCK_MODEL},
            usage_metadata={
                "input_tokens": prompt_chars // 4,
                "output_tokens": len(text) // 4,
                "total_tokens": prompt_chars // 4 + len(text) // 4,
            },
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._answer(messages, None))])

    def with_structured_output(
        self, schema: Any, *, include_raw: bool = False, **kwargs: Any
    ) -> Runnable:
        """Like a real model's: {"raw", "parsed", "parsing_error"} with include_raw=True."""

        def answer(messages: Any) -> Any:
            if hasattr(messages, "to_messages"):
                messages = messages.to_messages()
            raw = self._answer(messages, schema)
            try:
                parsed, error = schema.model_validate_json(raw.text), None
            except ValueError as problem:
                parsed, error = None, problem
            if include_raw:
                return {"raw": raw, "parsed": parsed, "parsing_error": error}
            if error is not None:
                raise error
            return parsed

        return RunnableLambda(answer, name="MockChatModel")
