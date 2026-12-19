"""Job type "investigation_multi": the multi-agent investigation (IIAPP-7, ADR 0027).

Chosen with AGENT_MODE=multi. Same payload, same report, same rules as the
single-agent "investigation" (investigation.py), whose steps the agents run:

    supervisor ─→ log_analyst ─→ supervisor ─→ engineer_question (only with gaps)
               ─→ knowledge_agent ─→ tools_agent ─→ rca_writer ─→ critic
               ─→ rca_revision (only if the critic sent the report back) ─→ report

The supervisor (app/agents/supervisor.py) runs between every two agents and
picks the next one from the state. Each agent has its own tool allow-list,
checked together with the permissions of the user who started the
investigation (app/agents/toolbox.py).

The critic replaces the single agent's second pass: it reads the citation
check of the RCA writer's report and either accepts it or sends it back,
with its notes, **once**. The revision is kept only if it is better
supported (app/ai/second_pass.py). Limits, checkpoints, retries and the
question to the engineer work as in single mode (app/workflows/graph_runner.py).
"""

from typing import Any

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.agents import supervisor as routing
from app.agents.toolbox import CRITIC, KNOWLEDGE_AGENT, LOG_ANALYST, RCA_WRITER, TOOLS_AGENT
from app.ai.citations import CitationCheck, describe
from app.core.config import get_settings
from app.jobs.registry import JobContext, JobStepDef, JobType, register
from app.jobs.types import investigation as single
from app.models.job import Job
from app.workflows.graph_runner import NodeFactory, WorkflowState, run_graph_job

NAME = "investigation_multi"
SUPERVISOR = "supervisor"

single.AGENT_OF_STEP.update(
    {
        LOG_ANALYST: LOG_ANALYST,
        routing.ENGINEER_QUESTION: LOG_ANALYST,
        KNOWLEDGE_AGENT: KNOWLEDGE_AGENT,
        TOOLS_AGENT: TOOLS_AGENT,
        RCA_WRITER: RCA_WRITER,
        CRITIC: CRITIC,
        routing.RCA_REVISION: RCA_WRITER,
    }
)


def supervise(context: JobContext) -> str:
    """Pick the next agent and keep the route, for "How it ran"."""
    data = context.state
    ask = get_settings().investigation_ask_engineer
    if "evidence_check" in data and "question_skipped" not in data:
        reason = routing.question_skipped(data, ask)
        if reason is not None:
            data["question_skipped"] = reason
    chosen = routing.next_agent(data, ask_engineer=ask)
    data["next_agent"] = chosen
    data["route"] = [*data.get("route", []), chosen]
    return f"Next: {chosen}. Route so far: {' → '.join(data['route'])}."


def log_analyst(context: JobContext) -> str:
    return f"{single.collect(context)} {single.check_evidence_step(context)}"


def engineer_question(context: JobContext) -> str:
    """The log analyst asks about the gaps (LangGraph interrupt, as in single mode)."""
    reason = single._refusal(context, single.Tool.ASK_ENGINEER)
    if reason is None:
        reason = single.ask_engineer(context)
    context.state["question_done"] = True
    return reason


def knowledge_agent(context: JobContext) -> str:
    parts = []
    for label, skip, run in (
        ("Knowledge base", single.skip_knowledge_search, single.search_knowledge),
        ("Similar incidents", single.skip_similar_incidents, single.similar_incidents),
    ):
        parts.append(f"{label}: {skip(context) or run(context)}")
    context.state["knowledge_done"] = True
    return " ".join(parts)


def tools_agent(context: JobContext) -> str:
    message = single.skip_external_tools(context) or single.external_tools(context)
    context.state["tools_done"] = True
    return message


def rca_writer(context: JobContext) -> str:
    single.preprocess(context)
    single.analyse(context)
    return single.validate(context)


def critic(context: JobContext) -> str:
    """Accept the report, or send it back once (the decision validate made with
    app/ai/second_pass.py: weak citations, within the token budget)."""
    data = context.state
    data["reviewed"] = True
    check = describe_check(data)
    if "weak_reason" in data:
        data["sent_back"] = True
        return f"Sent the report back to the RCA writer: {data['weak_reason']} {check}"
    return f"Accepted the report. {check} {data.get('second_pass_skipped', '')}".strip()


def describe_check(data: dict[str, Any]) -> str:
    return describe(CitationCheck.model_validate(data["citation_check"]))


def rca_revision(context: JobContext) -> str:
    retrieved = single.refine_retrieve(context)
    revised = single.refine_analyse(context)
    context.state["revised"] = True
    return f"{retrieved} {revised}"


# (node, what it does). The order is the order "How it ran" shows them in.
STEPS: tuple[tuple[str, Any], ...] = (
    (SUPERVISOR, supervise),
    (LOG_ANALYST, log_analyst),
    (routing.ENGINEER_QUESTION, engineer_question),
    (KNOWLEDGE_AGENT, knowledge_agent),
    (TOOLS_AGENT, tools_agent),
    (RCA_WRITER, rca_writer),
    (CRITIC, critic),
    (routing.RCA_REVISION, rca_revision),
    (routing.REPORT, single.save_report),
)


def after_supervisor(state: WorkflowState) -> str:
    return state["data"]["next_agent"]


def build_graph(node: NodeFactory) -> StateGraph:
    graph = StateGraph(WorkflowState)
    for name, run in STEPS:
        graph.add_node(name, node(name, run, None))
    graph.add_edge(START, SUPERVISOR)
    graph.add_conditional_edges(SUPERVISOR, after_supervisor, list(routing.AGENTS))
    for agent in routing.AGENTS:
        if agent != routing.REPORT:
            graph.add_edge(agent, SUPERVISOR)
    graph.add_edge(routing.REPORT, END)
    return graph


def unvisited_reason(step: str, data: dict[str, Any]) -> str:
    """Why the supervisor never sent work to an agent (shown in "How it ran")."""
    reason = single.unvisited_reason(step, data)
    if reason == single.NOTHING_TO_ANALYSE:
        return reason
    if step == routing.ENGINEER_QUESTION and "question_skipped" in data:
        return data["question_skipped"]
    return reason


def run(session: Session, job: Job) -> Job:
    return run_graph_job(session, job, build_graph, unvisited_reason)


register(JobType(NAME, tuple(JobStepDef(name, step) for name, step in STEPS), run=run))
