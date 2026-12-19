"""The supervisor of the multi-agent investigation (IIAPP-7, ADR 0027).

After every agent the supervisor looks at what the investigation knows so
far (the graph's state) and picks who works next. It is plain code, not a
model: routing is cheap, the same every time, testable offline, and a
hostile log line can't talk it into skipping the critic.

    log analyst      the evidence and its gaps (and a question, if needed)
    knowledge agent  knowledge base passages and similar past incidents
    tools agent      MCP servers and integrations (read tools only)
    RCA writer       the evidence pack, the model call, the citation check
    critic           accepts the report, or sends it back once
    RCA revision     the RCA writer's second draft, with the critic's notes
    report           saves the report and the suspected root causes
"""

from typing import Any

from app.agents.toolbox import CRITIC, KNOWLEDGE_AGENT, LOG_ANALYST, RCA_WRITER, TOOLS_AGENT
from app.preprocessing.evidence_check import NONE, THIN, EvidenceCheck

ENGINEER_QUESTION = "engineer_question"
RCA_REVISION = "rca_revision"
REPORT = "report"

QUESTIONS_OFF = "Skipped: questions are off (INVESTIGATION_ASK_ENGINEER=false)."
NO_GAPS = "Skipped: the log analyst found no gaps to ask about."


def question_skipped(data: dict[str, Any], ask_engineer: bool) -> str | None:
    """Why the log analyst won't ask the engineer, or None if it should."""
    if not ask_engineer:
        return QUESTIONS_OFF
    check = EvidenceCheck.from_json(data["evidence_check"])
    if check.level != THIN or not check.gaps:
        return NO_GAPS
    return None


def next_agent(data: dict[str, Any], *, ask_engineer: bool) -> str:
    """Who works next, from the state alone (the same state, the same answer)."""
    if "evidence_check" not in data:
        return LOG_ANALYST
    if EvidenceCheck.from_json(data["evidence_check"]).level == NONE:
        return REPORT  # nothing to analyse: no model call at all
    if "question_done" not in data and question_skipped(data, ask_engineer) is None:
        return ENGINEER_QUESTION
    if "knowledge_done" not in data:
        return KNOWLEDGE_AGENT
    if "tools_done" not in data:
        return TOOLS_AGENT
    if "report" not in data:
        return RCA_WRITER
    if "reviewed" not in data:
        return CRITIC
    if data.get("sent_back") and "revised" not in data:
        return RCA_REVISION  # the critic sends a report back once, never twice
    return REPORT


AGENTS = (
    LOG_ANALYST,
    ENGINEER_QUESTION,
    KNOWLEDGE_AGENT,
    TOOLS_AGENT,
    RCA_WRITER,
    CRITIC,
    RCA_REVISION,
    REPORT,
)
