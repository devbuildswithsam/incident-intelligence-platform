"""Versioned prompt templates (OPS-28).

Each prompt is a module named after its version (`rca_v1`). A new version is a
new module, never an edit of an old one, so every stored report can say
exactly which prompt produced it.

New investigations use the RCA prompt chosen by RCA_PROMPT_VERSION (default
rca_v2, OPS-42); `current_rca_prompt()` reads it. rca_v1 stays available so
the evaluation can compare the two.
"""

from types import ModuleType

from app.ai.prompts import kb_answer_v1, rca_v1, rca_v2

RCA_PROMPTS: dict[str, ModuleType] = {rca_v1.VERSION: rca_v1, rca_v2.VERSION: rca_v2}
CURRENT_KB_PROMPT = kb_answer_v1  # knowledge base questions (OPS-40)


def current_rca_prompt() -> ModuleType:
    # Imported here: settings are read when called, so tests can change them.
    from app.core.config import get_settings

    return RCA_PROMPTS[get_settings().rca_prompt_version]


__all__ = [
    "CURRENT_KB_PROMPT",
    "RCA_PROMPTS",
    "current_rca_prompt",
    "kb_answer_v1",
    "rca_v1",
    "rca_v2",
]
