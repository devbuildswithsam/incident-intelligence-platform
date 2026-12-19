"""Job type "investigation": the AI root cause analysis, as a LangGraph workflow
(OPS-28, ADR 0008; IIAPP-5, ADR 0025).

Payload: {"investigation_id": 5}. Twelve steps, the nodes of the graph:

    collect            the incident and what we know about it
    check_evidence     what there is to work with, and the gaps (OPS-62)
    ask_engineer       gaps found: stop and ask the engineer to upload more or
                       continue without (OPS-64); runs again once answered
    search_knowledge   knowledge base passages for the incident (OPS-42)
    similar_incidents  similar past incidents and their resolutions (OPS-42)
    external_tools     the read tools of the configured MCP servers, e.g. recent
                       deployments and alerts for the affected system (OPS-71),
                       and the reads of the active integrations, e.g. related
                       Jira issues (P7, OPS-76)
    preprocess  the evidence pack: the redacted log evidence summary (P2) plus
                the retrieved passages and incidents (within their share of
                the size limit), and its hash
    analyse     one LLM call with the versioned prompt
    validate    parse the answer as an RcaReport (one repair call if it's
                invalid), then check every citation against the evidence pack
    refine_retrieve  a weak report only (OPS-63): more targeted log lines
    refine_analyse   a weak report only: one more model call; the better of
                     the two reports is kept, both attempts are recorded
    report      save the validated report and one "suspected" root cause per
                suspected cause (engineers change the status, OPS-30)

The graph (build_graph):

    collect → check_evidence ─┬─ nothing to analyse ─────────────────────→ report
                              └→ ask_engineer → search_knowledge → similar_incidents
                                 → external_tools → preprocess → analyse → validate
    validate ─┬─ weak report → refine_retrieve → refine_analyse → report
              └─ otherwise ──────────────────────────────────────→ report

Each step keeps its output in `context.state` (the graph's state), saved in a
checkpoint after every step (app/workflows/checkpointer.py), so a retry
after a failed "analyse" (say, a rate limit) continues there and doesn't
rebuild the evidence, even in another process.

**The investigation adapts to its evidence (OPS-62).** Every step the graph
doesn't run is shown as skipped, with the reason, in "How it ran":

- nothing to analyse (no parsed logs, no timeline markers): the graph goes
  straight to the report. No model is called; the report says so and the
  evidence check lists what to upload.
- the two retrieval steps: skipped for prompts that don't use knowledge
  (rca_v1, ADR 0013), when INVESTIGATION_RETRIEVAL_SHARE is 0, and (the
  knowledge search) when the knowledge base has no ready documents.

- external_tools: skipped when no MCP server has `investigation_calls`
  and every integration is off (the default), or with
  INVESTIGATION_EXTERNAL_TOOLS=false. A server that doesn't answer is never
  fatal: its calls are recorded as failed and the report is written without
  them.
- ask_engineer: skipped unless the evidence is thin (some gaps), or with
  INVESTIGATION_ASK_ENGINEER=false. It asks with LangGraph's `interrupt`:
  the job waits until the engineer answers or the timeout answers
  "continue without".
- the second pass (refine_retrieve, refine_analyse): skipped when the
  first report is well supported, when INVESTIGATION_SECOND_PASS is false
  or when the token budget is nearly used up. There is never a third
  attempt (app/ai/second_pass.py).

**Tools (IIAPP-7, app/agents/toolbox.py):** each step uses its tools through
the toolbox, so it never does more than the user who started it may do: a
refused optional tool (knowledge, external tools, the question) is skipped
and audited; a refused model call fails the investigation. The multi-agent
graph (investigation_multi.py) runs these same steps inside its agents.

**Guardrails (IIAPP-8, app/guardrails/):** before the model sees the evidence,
instruction-like text in logs, passages, past incidents and tool results is
replaced with a marker (indirect prompt injection), and the model's report is
checked for unredacted data. What they did is saved on the investigation
(`guardrails`), shown to the engineer and audited.

**Limits (brief 7.2):** INVESTIGATION_MAX_STEPS and
INVESTIGATION_TIMEOUT_SECONDS (app/workflows/graph_runner.py), and
INVESTIGATION_TOKEN_BUDGET: no model call starts once the investigation's
calls have used it up.

The retrieval steps never fail the job: the embedder down or a rebuild in
progress means "skipped" (decided while running) and the report is written
from the log evidence.
"""

import hashlib
import json
from collections.abc import Callable
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import toolbox
from app.agents.toolbox import Tool
from app.ai import second_pass
from app.ai.citations import NOT_IN_PACK, as_json, check_citations, describe
from app.ai.errors import LLMError
from app.ai.llm import ChatLlm, StructuredRequest, build_llm
from app.ai.prompts import RCA_PROMPTS, second_pass_v1
from app.ai.rca_parsing import InvalidRcaAnswer, parse_rca_answer
from app.ai.rca_schema import RCA_SCHEMA_VERSION, RcaReport
from app.core.config import get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.evidence.ids import (
    DocumentChunkEvidence,
    IncidentEvidence,
    InvalidEvidenceId,
    ToolCallEvidence,
    find_evidence_ids,
    parse_evidence_id,
)
from app.evidence.knowledge_context import RetrievedItem, build_knowledge_block
from app.evidence.tool_context import (
    ToolBlock,
    ToolResult,
    build_tool_block,
    fill_placeholders,
    uses_missing,
)
from app.jobs.registry import JobContext, JobStepDef, JobType, register
from app.models.investigation import (
    NO_ANALYSIS_MODEL,
    NO_ANALYSIS_PROVIDER,
    Investigation,
    RcaReportRecord,
)
from app.models.job import Job
from app.models.llm_call import LlmCall
from app.models.log_file import LogFileStatus
from app.preprocessing.evidence_check import (
    NONE,
    THIN,
    EvidenceCheck,
    LogFileFact,
    check_evidence,
)
from app.repositories.document_repository import DocumentRepository
from app.repositories.error_group_repository import ErrorGroupRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.investigation_repository import InvestigationRepository
from app.repositories.log_entry_repository import LogEntryRepository
from app.repositories.log_file_repository import LogFileRepository
from app.repositories.timeline_marker_repository import TimelineMarkerRepository
from app.workflows.graph_runner import LimitExceeded, NodeFactory, WorkflowState, run_graph_job

NAME = "investigation"
PROMPTS = RCA_PROMPTS
NOT_SHOWN_KNOWLEDGE = "not one of the passages or incidents the model was shown"
NOT_SHOWN_TOOL = "not one of the tool results the model was shown"
NO_TOOLS = (
    "Skipped: no MCP server or integration is set up for investigations "
    "(investigation_calls in MCP_SERVERS, JIRA_ADAPTER, GRAFANA_ADAPTER, CRM_ADAPTER)."
)
TOOLS_OFF = "Skipped: INVESTIGATION_EXTERNAL_TOOLS is false."
TOOL_ACTOR = "incident-intelligence-ai"  # the audit actor of the investigation's tool calls
NOTHING_TO_ANALYSE = (
    "Skipped: there are no parsed logs or timeline markers to analyse (see the evidence check)."
)
NO_DOCUMENTS = "Skipped: the knowledge base has no ready documents."
NO_ANALYSIS_SUMMARY = (
    "Not enough evidence to analyse yet: this incident has no parsed log files and no "
    "timeline markers, so no AI analysis was run (nothing was sent to a model). "
    "Upload the logs listed under the evidence check, then investigate again."
)
ERROR_LEVELS = {"WARN", "ERROR", "FATAL"}
MAX_SERVICES = 500


def default_llm() -> ChatLlm:
    return build_llm(get_settings())


# Which chat model the job uses. Tests replace it with a scripted one.
make_llm: Callable[[], ChatLlm] = default_llm

# Leaves retrieved items out of the evidence (returns the reason, or None to
# keep one). Only the evaluation runner sets it, so that a scenario's own
# answer can't reach its evidence through a past incident or document.
retrieval_guard: Callable[[RetrievedItem], str | None] | None = None


def _investigation(context: JobContext) -> Investigation:
    investigation_id = int(context.payload["investigation_id"])
    investigation = InvestigationRepository(context.session).get(investigation_id)
    if investigation is None:
        raise LookupError(f"Investigation {investigation_id} no longer exists.")
    return investigation


# The agent of a multi-agent node (investigation_multi.py); every other step
# belongs to the single agent, which may use every tool.
AGENT_OF_STEP: dict[str, str] = {}


def _agent(context: JobContext) -> str:
    return AGENT_OF_STEP.get(context.step.name, toolbox.INVESTIGATOR)


def _refusal(context: JobContext, tool: Tool) -> str | None:
    """Why this step's agent may not use `tool` (audited), or None."""
    investigation_id = int(context.payload["investigation_id"])
    return toolbox.refusal(context.session, _agent(context), tool, investigation_id)


def _require(context: JobContext, tool: Tool) -> None:
    investigation_id = int(context.payload["investigation_id"])
    toolbox.require(context.session, _agent(context), tool, investigation_id)


def _guardrails(context: JobContext):
    from app.guardrails.service import GuardrailLog  # services import the job system

    return GuardrailLog(context.state.get("guardrails"))


def _keep_guardrails(context: JobContext, log, since: int) -> None:
    """Save what the guardrails did in this step: state, investigation, audit."""
    if len(log.entries) == since:
        return
    context.state["guardrails"] = log.entries
    investigation = _investigation(context)
    investigation.guardrails = list(log.entries)
    log.audit(context.session, "investigation", investigation.id, since)


def _checked_report(context: JobContext, report: RcaReport, source: str) -> RcaReport:
    """The report without unredacted data (the output guardrail)."""
    log = _guardrails(context)
    since = len(log.entries)
    cleaned = log.check_output(report.model_dump(mode="json"), source)
    _keep_guardrails(context, log, since)
    return report if len(log.entries) == since else RcaReport.model_validate(cleaned)


def _request(messages) -> StructuredRequest:
    return StructuredRequest(messages=messages, schema=RcaReport)


def collect(context: JobContext) -> str:
    investigation = _investigation(context)
    incident = IncidentRepository(context.session).get(investigation.incident_id)
    if incident is None:
        raise LookupError(f"Incident {investigation.incident_id} no longer exists.")
    files = LogFileRepository(context.session).list_for_incident(incident.id)
    parsed = sum(1 for f in files if f.status == LogFileStatus.PARSED)
    markers = TimelineMarkerRepository(context.session).list_for_incident(incident.id)
    context.state["incident_id"] = incident.id
    investigation.job_id = context.job.id  # normally linked already; makes sure
    return (
        f"{incident.title}: {parsed} parsed log file(s) of {len(files)}, "
        f"{len(markers)} timeline marker(s)."
    )


def check_evidence_step(context: JobContext) -> str:
    """What there is to work with and what's missing (OPS-62). No LLM."""
    _require(context, Tool.LOGS_READ)
    investigation = _investigation(context)
    incident_id = context.state["incident_id"]
    session = context.session
    incident = IncidentRepository(session).get(incident_id)
    files = [
        LogFileFact(f.original_name, f.status.value)
        for f in LogFileRepository(session).list_for_incident(incident_id)
    ]
    groups = ErrorGroupRepository(session)
    messages = (
        entry.message
        for entry in groups.error_candidates(incident_id)
        if entry.level in ERROR_LEVELS
    )
    check = check_evidence(
        files=files,
        error_messages=messages,
        services_with_logs=LogEntryRepository(session).distinct_values(
            incident_id, "service", MAX_SERVICES
        ),
        error_groups=len(groups.list_for_incident(incident_id, limit=10_000)),
        markers=len(TimelineMarkerRepository(session).list_for_incident(incident_id)),
        knowledge_documents=len(DocumentRepository(session).ready_ids()),
        affected_system=incident.affected_system if incident else None,
    )
    context.state["evidence_check"] = check.to_json()
    investigation.evidence_check = check.to_json()
    return check.summary()


def _evidence(context: JobContext) -> EvidenceCheck | None:
    data = context.state.get("evidence_check")
    return EvidenceCheck.from_json(data) if data else None


def _nothing_to_analyse(context: JobContext) -> bool:
    check = _evidence(context)
    return check is not None and check.level == NONE


# --- asking the engineer (OPS-64) -------------------------------------------------------

UPLOADED = "uploaded"
CONTINUE = "continue"
QUESTIONS_OFF = "Skipped: questions are off (INVESTIGATION_ASK_ENGINEER=false)."
NO_GAPS = "Skipped: the evidence check found no gaps to ask about."
MAX_GAPS_IN_QUESTION = 3


def skip_unless_gaps(context: JobContext) -> str | None:
    """Skip check for ask_engineer: only thin evidence (some gaps) is worth a
    question. (With nothing at all to analyse the graph doesn't get here.)"""
    if not get_settings().investigation_ask_engineer:
        return QUESTIONS_OFF
    check = _evidence(context)
    if check is None or check.level != THIN or not check.gaps:
        return NO_GAPS
    return _refusal(context, Tool.ASK_ENGINEER)


def _question(check: EvidenceCheck) -> str:
    gaps = [gap.description for gap in check.gaps[:MAX_GAPS_IN_QUESTION]]
    more = len(check.gaps) - len(gaps)
    listed = " ".join(gaps) + (f" (and {more} more)" if more else "")
    return (
        f"The evidence has gaps: {listed} Upload what's missing on the Logs tab and "
        'choose "I\'ve uploaded more", or continue without it.'
    )


def ask_engineer(context: JobContext) -> str:
    """Stop and ask whether to wait for more evidence (OPS-64), with LangGraph's
    `interrupt`. The job waits; the answer (JobService.answer, or the timeout's
    default) resumes the graph here, and `interrupt` returns it."""
    check = _evidence(context)
    assert check is not None  # skip_unless_gaps made sure
    given = interrupt(
        {
            "step": context.step.name,
            "question": _question(check),
            "options": [
                {"id": UPLOADED, "label": "I've uploaded more: check the evidence again"},
                {"id": CONTINUE, "label": "Continue without it"},
            ],
            "default": CONTINUE,
            "timeout_minutes": get_settings().investigation_question_timeout_minutes,
        }
    )
    context.state["answers"] = {**context.state.get("answers", {}), context.step.name: given}
    answer = given["option"]
    who = "Nobody answered in time" if given.get("timed_out") else f"{given['by']} answered"
    if answer == UPLOADED:
        summary = check_evidence_step(context)  # the uploads are in the database now
        return f"{who}: more evidence was uploaded. Checked again. {summary}"
    gaps = "; ".join(gap.description for gap in check.gaps)
    return f"{who}: continue without it. Analysing with these gaps: {gaps}"


def _uses_knowledge(context: JobContext) -> bool:
    prompt = PROMPTS[_investigation(context).prompt_version]
    return getattr(prompt, "USES_KNOWLEDGE", False)


def _retrieval_off(context: JobContext) -> str | None:
    """Why this investigation doesn't retrieve anything, or None if it does."""
    if not _uses_knowledge(context):
        version = _investigation(context).prompt_version
        return f"Skipped: prompt {version} uses the log evidence only."
    if get_settings().investigation_retrieval_share <= 0:
        return "Skipped: INVESTIGATION_RETRIEVAL_SHARE is 0 (retrieval is off)."
    return None


def _record_skip(context: JobContext, key: str, reason: str | None) -> str | None:
    """Keep a "skipped" result for the investigation's retrieval snapshot."""
    from app.services.investigation_knowledge_service import SKIPPED, RetrievalResult

    if reason is not None:
        context.state[key] = RetrievalResult(status=SKIPPED, message=reason).to_json()
    return reason


def skip_knowledge_search(context: JobContext) -> str | None:
    reason = _retrieval_off(context)
    if reason is None:
        check = _evidence(context)
        if check is not None and check.knowledge_documents == 0:
            reason = NO_DOCUMENTS
    if reason is None:
        reason = _refusal(context, Tool.KNOWLEDGE_SEARCH)
    return _record_skip(context, "knowledge_search", reason)


def skip_similar_incidents(context: JobContext) -> str | None:
    reason = _retrieval_off(context) or _refusal(context, Tool.SIMILAR_INCIDENTS)
    return _record_skip(context, "similar_incidents", reason)


def search_knowledge(context: JobContext) -> str:
    from app.services.investigation_knowledge_service import InvestigationKnowledgeService

    result = InvestigationKnowledgeService(context.session).search_knowledge(
        context.state["incident_id"], retrieval_guard
    )
    context.state["knowledge_search"] = result.to_json()
    return result.message


def similar_incidents(context: JobContext) -> str:
    from app.services.investigation_knowledge_service import InvestigationKnowledgeService

    result = InvestigationKnowledgeService(context.session).similar_incidents(
        context.state["incident_id"], retrieval_guard
    )
    context.state["similar_incidents"] = result.to_json()
    return result.message


def skip_external_tools(context: JobContext) -> str | None:
    """Skip when nothing is set up, or when the user may use none of it. What
    may be used goes into the state for external_tools ("tools_allowed")."""
    settings = get_settings()
    if not settings.investigation_external_tools:
        return TOOLS_OFF
    from app.services.integration_service import IntegrationService

    wanted = []
    if any(server.investigation_calls for server in settings.mcp_servers):
        wanted.append(Tool.MCP_READ)
    if IntegrationService(context.session).active():  # P7: Jira, Grafana, CRM
        wanted.append(Tool.INTEGRATION_READ)
    if not wanted:
        return NO_TOOLS
    refusals = {tool: _refusal(context, tool) for tool in wanted}
    allowed = [tool.value for tool, reason in refusals.items() if reason is None]
    context.state["tools_allowed"] = allowed
    if not allowed:
        return " ".join(reason for reason in refusals.values() if reason)
    return None


def _placeholder_values(context: JobContext) -> dict[str, str]:
    incident = IncidentRepository(context.session).get(context.state["incident_id"])
    if incident is None:
        raise LookupError("The incident no longer exists.")
    moment = incident.started_at or incident.detected_at or incident.created_at
    return {
        "{affected_system}": (incident.affected_system or "").strip(),
        "{started_at}": moment.isoformat() if moment else "",
        "{incident_ref}": incident.external_ref or "",
    }


def external_tools(context: JobContext) -> str:
    """Call each server's `investigation_calls` (read tools only; the arguments
    come from the incident, never from the model), then the reads each active
    integration plans for the incident (P7: Jira, Grafana, CRM). Never fails
    the job."""
    from app.models.mcp_tool_call import McpCallStatus
    from app.services.integration_service import IntegrationService
    from app.services.mcp_tool_service import UNREACHABLE, McpToolService

    investigation = _investigation(context)
    values = _placeholder_values(context)
    allowed = context.state.get("tools_allowed", [Tool.MCP_READ, Tool.INTEGRATION_READ])
    servers = get_settings().mcp_servers if Tool.MCP_READ in allowed else []
    service = McpToolService(context.session, actor=TOOL_ACTOR)
    answered: list[int] = []
    notes: list[str] = []
    total = 0

    def note(name: str, call: Any) -> bool:
        """Keep the call's ID if it answered; else note why. True: unreachable."""
        if call.status == McpCallStatus.SUCCEEDED:
            answered.append(call.id)
            return False
        notes.append(f"{name}: {call.status.value} ({(call.error or '')[:160]})")
        return (call.error or "").startswith(UNREACHABLE)

    for server in servers:
        unreachable = False
        for planned in server.investigation_calls:
            total += 1
            name = f"{server.name}/{planned.tool}"
            if unreachable:
                notes.append(f"{name}: not called (the server didn't answer)")
                continue
            if uses_missing(planned.arguments, values):
                notes.append(f"{name}: not called (the incident has no value for it)")
                continue
            context.progress(f"Asking {name}…")
            call = service.call_read(
                server.name,
                planned.tool,
                fill_placeholders(planned.arguments, values),
                investigation_id=investigation.id,
            )
            unreachable = note(name, call)

    integrations = IntegrationService(context.session, actor=TOOL_ACTOR)
    incident = IncidentRepository(context.session).get(context.state["incident_id"])
    if incident is not None and Tool.INTEGRATION_READ in allowed:
        facts = integrations.incident_facts(incident)
        for adapter in integrations.active():
            unreachable = False
            for operation, arguments in integrations.planned_reads(adapter.name, facts):
                total += 1
                name = f"{adapter.name}/{operation}"
                if unreachable:
                    notes.append(f"{name}: not called ({adapter.name} didn't answer)")
                    continue
                context.progress(f"Asking {name}…")
                call = integrations.call(
                    adapter.name, operation, arguments, investigation_id=investigation.id
                )
                unreachable = note(name, call)

    context.state["tool_call_ids"] = answered
    message = f"{len(answered)} of {total} external tool call(s) answered."
    return message + (" " + "; ".join(notes) + "." if notes else "")


def _tool_results(context: JobContext) -> list[ToolResult]:
    from app.models.mcp_tool_call import McpToolCall

    results = []
    for call_id in context.state.get("tool_call_ids", []):
        call = context.session.get(McpToolCall, call_id)
        if call is not None and call.result:
            results.append(
                ToolResult(call.evidence_id, call.server, call.tool, call.arguments, call.result)
            )
    return results


def preprocess(context: JobContext) -> str:
    # Imported here: services import the job system (circular otherwise).
    from app.services.evidence_service import EvidenceService
    from app.services.investigation_knowledge_service import RetrievalResult

    investigation = _investigation(context)
    settings = get_settings()
    total = settings.evidence_summary_max_chars

    # Retrieved items first take at most their share of the budget; the log
    # evidence gets everything else (so always at least 1 - share of it).
    searches = {
        key: RetrievalResult.from_json(context.state[key])
        for key in ("knowledge_search", "similar_incidents")
        if key in context.state and _uses_knowledge(context)
    }
    items = [item for result in searches.values() for item in result.items]
    block = build_knowledge_block(items, int(total * settings.investigation_retrieval_share))
    # External tool results (OPS-71) take at most their share too, inside the
    # incident's evidence. With no tool results nothing changes at all.
    tool_results = _tool_results(context)
    tools_budget = int(total * settings.investigation_tools_share)
    tools = build_tool_block(tool_results, tools_budget) if tool_results else ToolBlock()
    summary = EvidenceService(context.session, total - len(block.text) - len(tools.text)).summary(
        investigation.incident_id
    )
    # Indirect prompt injection (IIAPP-8): instructions hidden in the logs, the
    # tool results or the reference material are removed before the model sees them.
    log = _guardrails(context)
    since = len(log.entries)
    log_text = log.neutralise(summary.text, "logs")
    tool_text = log.neutralise(tools.text, "tool_results") if tools.text else ""
    knowledge_text = log.neutralise(block.text, "knowledge") if block.text else ""
    _keep_guardrails(context, log, since)
    evidence = log_text + ("\n\n" + tool_text if tool_text else "")

    pack = evidence + ("\n\n" + knowledge_text if knowledge_text else "")
    digest = hashlib.sha256(pack.encode("utf-8")).hexdigest()
    investigation.evidence_hash = digest
    investigation.evidence_chars = len(evidence) + len(knowledge_text)
    investigation.evidence_truncated = (
        summary.truncated or bool(block.left_out) or bool(tools.left_out)
    )
    if tool_results:
        investigation.tool_evidence = {
            "budget_chars": tools_budget,
            "used_chars": len(tools.text),
            "in_pack": [result.evidence_id for result in tools.included],
            "left_out": [result.evidence_id for result in tools.left_out],
        }
    if searches:
        investigation.retrieval = {
            **{key: result.to_json() for key, result in searches.items()},
            "budget_chars": int(total * settings.investigation_retrieval_share),
            "used_chars": len(block.text),
            "in_pack": [item.evidence_id for item in block.included],
            "left_out": [item.evidence_id for item in block.left_out],
        }
    # Redacted text only: this is what the model will see. The pack's IDs are
    # the log evidence's IDs plus the retrieved items' own IDs (not IDs that
    # happen to be written inside a retrieved document).
    context.state["evidence"] = evidence
    context.state["tool_block"] = tool_text
    context.state["knowledge"] = knowledge_text
    # IDs inside a tool's answer don't count: only the block's own EV-TOOL IDs.
    context.state["pack_ids"] = (
        summary.evidence_ids
        + [result.evidence_id for result in tools.included]
        + [item.evidence_id for item in block.included]
    )
    context.state["evidence_hash"] = digest
    shortened = " (shortened to fit the size limit)" if summary.truncated else ""
    removed = len(log.entries) - since
    guarded = f" Guardrail: removed {removed} instruction-like text(s)." if removed else ""
    knowledge = ""
    if searches:
        knowledge = (
            f" Reference material: {len(block.included)} item(s), {len(block.text):,} characters"
        )
        knowledge += f" ({len(block.left_out)} didn't fit)." if block.left_out else "."
    external = ""
    if tool_results:
        external = f" External tool results: {len(tools.included)}, {len(tools.text):,} characters"
        external += f" ({len(tools.left_out)} didn't fit)." if tools.left_out else "."
    return (
        f"Redacted evidence summary: {len(summary.text):,} characters, "
        f"{summary.groups_included} error group(s){shortened}.{external}{knowledge}{guarded}"
    )


def _messages(context: JobContext, prompt):
    if getattr(prompt, "USES_KNOWLEDGE", False):
        return prompt.build_messages(context.state["evidence"], context.state.get("knowledge", ""))
    return prompt.build_messages(context.state["evidence"])


def _repair_messages(context: JobContext, prompt, answer: str, problems: list[str]):
    if getattr(prompt, "USES_KNOWLEDGE", False):
        return prompt.build_repair_messages(
            context.state["evidence"], answer, problems, context.state.get("knowledge", "")
        )
    return prompt.build_repair_messages(context.state["evidence"], answer, problems)


def tokens_used(session: Session, investigation_id: int) -> int:
    """Model tokens (in + out) this investigation's calls have used so far."""
    used = session.scalar(
        select(
            func.coalesce(func.sum(func.coalesce(LlmCall.input_tokens, 0)), 0)
            + func.coalesce(func.sum(func.coalesce(LlmCall.output_tokens, 0)), 0)
        ).where(LlmCall.investigation_id == investigation_id)
    )
    return int(used or 0)


def _within_budget(context: JobContext, purpose: str) -> None:
    """No model call once the token budget is used up (brief 7.2)."""
    budget = get_settings().investigation_token_budget
    used = tokens_used(context.session, _investigation(context).id)
    if used >= budget:
        raise LimitExceeded(
            f"Token budget used up before the {purpose} call: {used:,} of {budget:,} tokens "
            "(INVESTIGATION_TOKEN_BUDGET)."
        )


def analyse(context: JobContext) -> str:
    from app.services.llm_service import CallContext, LlmService

    investigation = _investigation(context)
    _require(context, Tool.MODEL_CALL)
    _within_budget(context, "analysis")
    prompt = PROMPTS[investigation.prompt_version]
    llm = make_llm()
    context.progress(f"Waiting for {llm.name} / {llm.model}…")
    response = LlmService(context.session, llm).generate_structured(
        _request(_messages(context, prompt)),
        CallContext(
            purpose="rca",
            prompt_version=prompt.VERSION,
            investigation_id=investigation.id,
            job_id=context.job.id,
        ),
    )
    investigation.provider = response.provider
    investigation.model = response.model
    context.state["answer"] = response.text
    context.state["provider"] = response.provider
    context.state["model"] = response.model
    tokens = f"{response.input_tokens or '?'} tokens in, {response.output_tokens or '?'} out"
    return f"{response.provider} / {response.model} answered ({tokens})."


def validate(context: JobContext) -> str:
    from app.services.llm_service import CallContext, LlmService

    answer = context.state["answer"]
    try:
        report = parse_rca_answer(answer)
        repaired = False
    except InvalidRcaAnswer as first:
        investigation = _investigation(context)
        prompt = PROMPTS[investigation.prompt_version]
        _within_budget(context, "repair")
        llm = make_llm()
        context.progress(f"Answer invalid ({len(first.problems)} problem(s)); asking once more…")
        messages = _repair_messages(context, prompt, answer, first.problems)
        response = LlmService(context.session, llm).generate_structured(
            _request(messages),
            CallContext(
                purpose="rca_repair",
                prompt_version=prompt.VERSION,
                investigation_id=investigation.id,
                job_id=context.job.id,
            ),
        )
        try:
            report = parse_rca_answer(response.text)
        except InvalidRcaAnswer as second:
            raise InvalidRcaAnswer(
                ["Still invalid after one repair attempt:", *second.problems]
            ) from second
        repaired = True
        context.state["model"] = response.model
    report = _checked_report(context, report, "report")
    pack_ids = _pack_ids(context)
    check = check_citations(report, pack_ids, explain=_citation_explainer(context))
    context.state["report"] = report.model_dump(mode="json")
    context.state["repaired"] = repaired
    context.state["citation_check"] = as_json(check)
    decide_second_pass(context)
    fixed = " after one repair" if repaired else ""
    return (
        f"Valid RCA report{fixed}: {len(report.findings)} finding(s), "
        f"{len(report.suspected_causes)} suspected cause(s). {describe(check)}"
    )


# --- the second pass (OPS-63) ----------------------------------------------------------

SECOND_PASS_OFF = "Skipped: the second pass is off (INVESTIGATION_SECOND_PASS=false)."


def decide_second_pass(context: JobContext) -> None:
    """Only a weak first report gets a second pass (the graph reads the decision:
    `weak_reason`, or why not in `second_pass_skipped`)."""
    settings = get_settings()
    context.state.pop("weak_reason", None)
    context.state.pop("second_pass_skipped", None)
    check = context.state.get("citation_check")
    weak = second_pass.weak_reason(check, settings.investigation_second_pass_min_citation_score)
    if not settings.investigation_second_pass:
        reason = SECOND_PASS_OFF
    elif weak is None:
        reason = second_pass.well_supported(check)
    else:
        # The second analysis costs about as much as the first: it must fit.
        used = tokens_used(context.session, _investigation(context).id)
        budget = settings.investigation_token_budget
        if used * 2 > budget:
            reason = (
                f"Skipped: the report is weak but a second analysis wouldn't fit the token "
                f"budget ({used:,} of {budget:,} tokens used, INVESTIGATION_TOKEN_BUDGET)."
            )
        else:
            context.state["weak_reason"] = weak
            return
    context.state["second_pass_skipped"] = reason


def _pack_ids(context: JobContext) -> list[str]:
    """The IDs the model was shown. An empty pack stays empty: scanning the
    evidence text would make IDs that a log line merely mentions citable
    (OPS-89). Only a job saved before pack_ids existed falls back to it."""
    if "pack_ids" in context.state:
        return list(context.state["pack_ids"])
    return find_evidence_ids(context.state["evidence"])


def refine_retrieve(context: JobContext) -> str:
    from app.services.second_pass_service import SecondPassService

    check = context.state["citation_check"]
    knowledge = context.state.get("knowledge", "")
    tools = context.state.get("tool_block", "")
    first_pack = _pack_ids(context)
    extra = SecondPassService(context.session).extra_evidence(
        context.state["incident_id"],
        get_settings().evidence_summary_max_chars - len(knowledge) - len(tools),
        first_pack,
        second_pass.invalid_ids(check),
        second_pass.claim_keywords(context.state["report"], check),
    )
    pack_ids = [*first_pack, *extra.summary_ids, *extra.evidence_ids]
    log = _guardrails(context)
    since = len(log.entries)
    extra_text = log.neutralise(extra.evidence, "logs")
    _keep_guardrails(context, log, since)
    # The external tool results stay in the evidence for the second analysis.
    context.state["second_evidence"] = extra_text + ("\n\n" + tools if tools else "")
    context.state["second_pack_ids"] = list(dict.fromkeys(pack_ids))
    context.state["extra_lines"] = len(extra.evidence_ids)
    searched = f" (searched the logs for: {', '.join(extra.keywords)})" if extra.keywords else ""
    cited = (
        f"; {extra.from_cited_ids} of them behind IDs the model cited but wasn't shown"
        if extra.from_cited_ids
        else ""
    )
    return (
        f"{context.state['weak_reason']} Found {len(extra.evidence_ids)} more log line(s)"
        f"{cited}{searched}."
    )


def _record_attempts(context: JobContext, attempts: list[dict]) -> None:
    _investigation(context).attempts = attempts
    context.state["attempts"] = attempts


def _keep_first(context: JobContext, error: str) -> str:
    """The second attempt failed: the first report stays, and that is recorded."""
    first = second_pass.attempt_summary(
        1,
        provider=context.state.get("provider"),
        model=context.state.get("model"),
        check=context.state["citation_check"],
        kept=True,
    )
    second = second_pass.attempt_summary(
        2,
        provider=None,
        model=None,
        check=None,
        kept=False,
        extra_lines=context.state.get("extra_lines"),
        error=error,
    )
    _record_attempts(context, [first, second])
    return f"Second analysis failed ({error}). Kept the first report."


def _score(check: dict) -> str:
    return "no citations" if check.get("score") is None else f"{check['score']:.0%}"


def refine_analyse(context: JobContext) -> str:
    from app.services.llm_service import CallContext, LlmService

    investigation = _investigation(context)
    prompt = PROMPTS[investigation.prompt_version]
    first_report = context.state["report"]
    first_check = context.state["citation_check"]
    knowledge = context.state.get("knowledge", "")
    messages = second_pass_v1.build_messages(
        prompt,
        context.state["second_evidence"],
        knowledge,
        json.dumps(first_report, ensure_ascii=False),
        second_pass.problems(first_check),
        context.state.get("extra_lines", 0),
    )
    try:
        _require(context, Tool.MODEL_CALL)
        _within_budget(context, "second analysis")
    except (LimitExceeded, toolbox.ToolNotAllowed) as error:
        return _keep_first(context, str(error))
    llm = make_llm()
    context.progress(f"Second analysis: waiting for {llm.name} / {llm.model}…")
    try:
        response = LlmService(context.session, llm).generate_structured(
            _request(messages),
            CallContext(
                purpose="rca_second_pass",
                prompt_version=f"{prompt.VERSION}+{second_pass_v1.VERSION}",
                investigation_id=investigation.id,
                job_id=context.job.id,
            ),
        )
    except LLMError as error:
        return _keep_first(context, f"the model call failed: {error}")
    try:
        report = parse_rca_answer(response.text)
    except InvalidRcaAnswer as error:
        return _keep_first(
            context, f"the answer was not a valid report ({len(error.problems)} problem(s))"
        )

    report = _checked_report(context, report, "report")
    pack_ids = context.state["second_pack_ids"]
    check = as_json(check_citations(report, pack_ids, explain=_citation_explainer(context)))
    second_report = report.model_dump(mode="json")
    keep_second = second_pass.second_is_better(first_check, check)
    first = second_pass.attempt_summary(
        1,
        provider=context.state.get("provider"),
        model=context.state.get("model"),
        check=first_check,
        kept=not keep_second,
        report=first_report if keep_second else None,
    )
    second = second_pass.attempt_summary(
        2,
        provider=response.provider,
        model=response.model,
        check=check,
        kept=keep_second,
        report=None if keep_second else second_report,
        extra_lines=context.state.get("extra_lines"),
    )
    _record_attempts(context, [first, second])
    if keep_second:
        evidence = context.state["second_evidence"]
        pack = evidence + ("\n\n" + knowledge if knowledge else "")
        digest = hashlib.sha256(pack.encode("utf-8")).hexdigest()
        investigation.evidence_hash = digest
        investigation.evidence_chars = len(evidence) + len(knowledge)
        investigation.provider = response.provider
        investigation.model = response.model
        context.state.update(
            evidence=evidence,
            pack_ids=pack_ids,
            evidence_hash=digest,
            report=second_report,
            citation_check=check,
            repaired=False,
            provider=response.provider,
            model=response.model,
        )
    kept = (
        "Kept the second report."
        if keep_second
        else "Kept the first report (the second one wasn't better supported)."
    )
    return (
        f"Second analysis: citation score {_score(first_check)} → {_score(check)}, unsupported "
        f"claims {first_check['unsupported_claims']} → {check['unsupported_claims']}. {kept}"
    )


def _citation_explainer(context: JobContext):
    """Why an ID outside the evidence pack doesn't count, in plain words."""
    from app.services.evidence_service import EvidenceService

    evidence = EvidenceService(context.session)
    incident_id = context.state["incident_id"]

    def explain(evidence_id: str) -> str:
        try:
            ref = parse_evidence_id(evidence_id)
            if isinstance(ref, DocumentChunkEvidence | IncidentEvidence):
                return NOT_SHOWN_KNOWLEDGE
            if isinstance(ref, ToolCallEvidence):
                return NOT_SHOWN_TOOL
        except InvalidEvidenceId:
            return "not a valid evidence ID"
        try:
            resolved = evidence.resolve(evidence_id)
        except NotFoundError:
            return "doesn't exist"
        except RequestRejected:
            return "not a valid evidence ID"
        if resolved.incident_id != incident_id:
            return "belongs to another incident"
        return f"{NOT_IN_PACK} (the model wasn't shown it)"

    return explain


def _no_analysis_report(context: JobContext, investigation: Investigation) -> str:
    """Nothing to analyse: a short report written without a model, no root causes."""
    content = RcaReport(summary=NO_ANALYSIS_SUMMARY).model_dump(mode="json")
    values = {
        "incident_id": investigation.incident_id,
        "schema_version": RCA_SCHEMA_VERSION,
        "prompt_version": investigation.prompt_version,
        "provider": NO_ANALYSIS_PROVIDER,
        "model": NO_ANALYSIS_MODEL,
        "evidence_hash": hashlib.sha256(b"").hexdigest(),
        "content": content,
        "repaired": False,
        "citation_score": None,
        "citation_check": None,
    }
    if investigation.report is None:
        InvestigationRepository(context.session).add_report(
            RcaReportRecord(investigation_id=investigation.id, **values)
        )
    else:
        for key, value in values.items():
            setattr(investigation.report, key, value)
    return "No AI analysis: there was nothing to analyse. The report lists what to upload."


def save_report(context: JobContext) -> str:
    investigation = _investigation(context)
    if _nothing_to_analyse(context):
        return _no_analysis_report(context, investigation)
    content = context.state["report"]
    values = {
        "incident_id": investigation.incident_id,
        "schema_version": RCA_SCHEMA_VERSION,
        "prompt_version": investigation.prompt_version,
        "provider": context.state["provider"],
        "model": context.state["model"],
        "evidence_hash": context.state["evidence_hash"],
        "content": content,
        "repaired": context.state["repaired"],
        "citation_score": context.state["citation_check"]["score"],
        "citation_check": context.state["citation_check"],
    }
    if investigation.report is None:
        InvestigationRepository(context.session).add_report(
            RcaReportRecord(investigation_id=investigation.id, **values)
        )
    else:  # a retry after this step was interrupted: overwrite, don't duplicate
        for key, value in values.items():
            setattr(investigation.report, key, value)

    # One root cause per suspected cause, always with status "suspected" (OPS-30).
    from app.services.root_cause_service import RootCauseService

    unsupported = {
        item["index"]
        for item in context.state["citation_check"]["items"]
        if item["section"] == "suspected_causes" and not item["supported"]
    }
    causes = RootCauseService(context.session).create_from_report(
        investigation.incident_id, investigation.id, content["suspected_causes"], unsupported
    )
    return (
        f"Report saved with prompt {investigation.prompt_version} and model {values['model']}; "
        f"{len(causes)} suspected root cause(s) added."
    )


# The graph's nodes: (step, what it does, why it may be skipped). Their order
# is the order "How it ran" shows them in.
STEPS: tuple[tuple[str, Any, Any], ...] = (
    ("collect", collect, None),
    ("check_evidence", check_evidence_step, None),
    ("ask_engineer", ask_engineer, skip_unless_gaps),
    ("search_knowledge", search_knowledge, skip_knowledge_search),
    ("similar_incidents", similar_incidents, skip_similar_incidents),
    ("external_tools", external_tools, skip_external_tools),
    ("preprocess", preprocess, None),
    ("analyse", analyse, None),
    ("validate", validate, None),
    ("refine_retrieve", refine_retrieve, None),
    ("refine_analyse", refine_analyse, None),
    ("report", save_report, None),
)


def after_evidence_check(state: WorkflowState) -> str:
    """Nothing to analyse: straight to the report (no model call)."""
    check = state["data"].get("evidence_check")
    if check and EvidenceCheck.from_json(check).level == NONE:
        return "report"
    return "ask_engineer"


def after_validation(state: WorkflowState) -> str:
    """A weak report gets one second pass (decide_second_pass decided)."""
    return "refine_retrieve" if "weak_reason" in state["data"] else "report"


def build_graph(node: NodeFactory) -> StateGraph:
    graph = StateGraph(WorkflowState)
    for name, run, skip in STEPS:
        graph.add_node(name, node(name, run, skip))
    graph.add_edge(START, "collect")
    graph.add_edge("collect", "check_evidence")
    graph.add_conditional_edges("check_evidence", after_evidence_check, ["ask_engineer", "report"])
    chain = ["ask_engineer", "search_knowledge", "similar_incidents", "external_tools"]
    chain += ["preprocess", "analyse", "validate"]
    for before, after in zip(chain, chain[1:], strict=False):
        graph.add_edge(before, after)
    graph.add_conditional_edges("validate", after_validation, ["refine_retrieve", "report"])
    graph.add_edge("refine_retrieve", "refine_analyse")
    graph.add_edge("refine_analyse", "report")
    graph.add_edge("report", END)
    return graph


def unvisited_reason(step: str, data: dict[str, Any]) -> str:
    """Why the graph didn't go through a step (shown in "How it ran")."""
    check = data.get("evidence_check")
    if check and EvidenceCheck.from_json(check).level == NONE:
        return NOTHING_TO_ANALYSE
    return data.get("second_pass_skipped") or "Skipped: not needed."


def run(session: Session, job: Job) -> Job:
    return run_graph_job(session, job, build_graph, unvisited_reason)


register(JobType(NAME, tuple(JobStepDef(name, step) for name, step, _ in STEPS), run=run))
