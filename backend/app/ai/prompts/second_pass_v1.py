"""Prompt second_pass_v1: one more try for a weak RCA report (OPS-63).

It wraps the investigation's own prompt (rca_v1 or rca_v2, unchanged): the
same system rules and fenced evidence, now with the extra log lines at the
end of <evidence>; then the model's first answer; then what the citation
check found wrong with it. The problems are written by Incident Intelligence (section,
position, cited ID, reason), never copied from the logs, so no untrusted
text reaches the instructions.

Never edit a released prompt in place: copy it to second_pass_v2.
"""

from types import ModuleType

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

VERSION = "second_pass_v1"

FEEDBACK = """\
Your previous answer is above. Incident Intelligence checked every citation against the
evidence you were shown and found these problems:
{problems}

{extra}

Write the RCA report again as one JSON object that matches the schema:
- Cite only evidence IDs that appear in <evidence> or <knowledge>, exactly as written.
- Keep a claim only if the evidence supports it. Rewrite or drop the others; if
  a cause has no supporting evidence, drop it or say in "missing_evidence" what
  would show it.
- All the earlier rules still apply. No text outside the JSON."""

EXTRA = (
    "{count} more log line(s) from this incident were added at the end of "
    '<evidence>, under "ADDITIONAL EVIDENCE (second pass)".'
)
NO_EXTRA = "No more relevant log lines were found, so the evidence is the same as before."


def build_messages(
    prompt: ModuleType,
    evidence: str,
    knowledge: str,
    first_answer: str,
    problems: list[str],
    extra_lines: int,
) -> list[BaseMessage]:
    """`prompt` is the investigation's own prompt module; `evidence` already
    holds the extra lines (redacted). The base prompt fences both blocks."""
    if getattr(prompt, "USES_KNOWLEDGE", False):
        base = prompt.build_messages(evidence, knowledge)
    else:
        base = prompt.build_messages(evidence)
    listed = "\n".join(f"- {problem}" for problem in problems) or "- (none listed)"
    extra = EXTRA.format(count=extra_lines) if extra_lines else NO_EXTRA
    return [
        *base,
        AIMessage(first_answer),
        HumanMessage(FEEDBACK.format(problems=listed, extra=extra)),
    ]
