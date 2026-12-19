"""Run a LangGraph workflow as a job (IIAPP-5, ADR 0025).

The job table stays the queue and the job's step rows stay what the UI shows
("How it ran", live progress). The graph decides **which** steps run and in
what order; this module keeps the step rows in step with it:

- a node starting marks its row "running"; a node finishing marks it
  "succeeded" (with the step's message) or "skipped" (with the reason);
- rows the graph routed around are marked "skipped", with the reason the
  workflow gives (`unvisited_reason`), as soon as a later step starts;
- a node calling LangGraph's `interrupt(question)` stops the run: the job
  waits, with the question, until someone answers (or the timeout picks the
  default, JobService.expire_questions). The answer resumes the graph with
  `Command(resume=answer)`; the node runs again and `interrupt` returns it;
- a failing node fails the job; a retry continues the graph at that node,
  because its checkpoint (app/workflows/checkpointer.py) has everything the
  earlier nodes produced.

Limits (brief 7.2): at most INVESTIGATION_MAX_STEPS graph steps (LangGraph's
recursion limit) and INVESTIGATION_TIMEOUT_SECONDS of running time per run.
The token budget is the workflow's own business (it knows its model calls).
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from time import monotonic
from typing import Any, TypedDict

from langgraph.errors import GraphRecursionError
from langgraph.graph import StateGraph
from langgraph.types import Command
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.jobs.registry import MAX_MESSAGE, JobContext, SkipCheck, StepFunction
from app.jobs.runner import describe_error, fail_job, now
from app.models.job import Job, JobStatus, StepStatus
from app.workflows.checkpointer import get_checkpointer

logger = logging.getLogger(__name__)

WAITING_ACTOR = "incident-intelligence"  # the audit actor of "job.waiting" (as in v1)


class WorkflowState(TypedDict):
    """The graph's state: the steps' shared results (JSON-friendly), the same
    dictionary a step sees as `context.state` and the job keeps as `result`."""

    data: dict[str, Any]


class LimitExceeded(RuntimeError):
    """A workflow went past one of its limits (steps, time, tokens)."""


NodeFactory = Callable[[str, StepFunction, SkipCheck | None], Callable[[WorkflowState], Any]]
GraphBuilder = Callable[[NodeFactory], StateGraph]
UnvisitedReason = Callable[[str, dict[str, Any]], str]


def thread_id(job: Job) -> str:
    """One LangGraph thread (checkpoint history) per job."""
    return f"job-{job.id}"


def run_graph_job(
    session: Session, job: Job, build: GraphBuilder, unvisited_reason: UnvisitedReason
) -> Job:
    """Run (or continue) the job's graph. Never raises for a failing step."""
    settings = get_settings()
    checkpointer = get_checkpointer()
    rows = {row.name: row for row in job.steps}
    order = [row.name for row in job.steps]
    deadline = monotonic() + settings.investigation_timeout_seconds

    def skip_passed(name: str, data: dict[str, Any]) -> None:
        """Mark the steps before `name` that the graph routed around as skipped."""
        for earlier in order[: order.index(name)]:
            row = rows[earlier]
            if row.status == StepStatus.PENDING:
                row.status = StepStatus.SKIPPED
                row.finished_at = now()
                row.message = unvisited_reason(earlier, data)[:MAX_MESSAGE]

    def node(name: str, run: StepFunction, skip: SkipCheck | None = None):
        def call(state: WorkflowState) -> WorkflowState:
            data = dict(state["data"])
            skip_passed(name, data)
            # Every node run, in order (revisits too): the evaluation's trajectory (IIAPP-9).
            data["visited"] = [*data.get("visited", []), name]
            row = rows[name]
            row.status = StepStatus.RUNNING
            row.started_at = job.heartbeat_at = now()
            row.finished_at = None
            row.message = None
            session.commit()
            if monotonic() >= deadline:  # this step fails; a retry starts it again
                raise LimitExceeded(
                    f"The investigation ran longer than {settings.investigation_timeout_seconds} "
                    "seconds (INVESTIGATION_TIMEOUT_SECONDS). Retry to continue where it stopped."
                )

            context = JobContext(session=session, job=job, step=row, state=data)
            reason = skip(context) if skip is not None else None
            if reason is not None:
                row.status = StepStatus.SKIPPED
                row.message = reason[:MAX_MESSAGE]
            else:
                message = run(context)  # may interrupt (ask a person) or raise
                row.status = StepStatus.SUCCEEDED
                if message is not None:
                    row.message = message[:MAX_MESSAGE]
            row.finished_at = job.heartbeat_at = now()
            job.result = dict(data)  # a new dict, so SQLAlchemy sees the change
            session.commit()
            return {"data": data}

        return call

    graph = build(node).compile(checkpointer=checkpointer)
    config: Any = {
        "configurable": {"thread_id": thread_id(job)},
        "recursion_limit": settings.investigation_max_steps,
    }
    try:
        result = graph.invoke(_input(graph, config, job), config)
    except GraphRecursionError:
        return _failed(
            session,
            job,
            f"Stopped after {settings.investigation_max_steps} steps "
            "(INVESTIGATION_MAX_STEPS): the workflow didn't finish.",
        )
    except Exception as error:  # a failing step must not stop the worker
        logger.exception("Job %s failed", job.id)
        return _failed(session, job, describe_error(error))

    interrupts = result.get("__interrupt__")
    if interrupts:
        return _wait(session, job, rows, interrupts[0].value)

    data = dict(result["data"])
    skip_passed(order[-1], data)
    job.result = data
    job.status = JobStatus.SUCCEEDED
    job.finished_at = now()
    job.error = None
    session.commit()
    checkpointer.delete_thread(thread_id(job))  # done: the job rows keep the record
    return job


def _input(graph, config, job: Job) -> Any:
    """What to start the graph with: an answer, a retry, or the beginning."""
    snapshot = graph.get_state(config)
    asking = [task.name for task in snapshot.tasks if task.interrupts]
    if asking:  # it stopped to ask; JobService.answer stored the answer
        answer = (job.result or {}).get("answers", {}).get(asking[0])
        if answer is None:
            raise LookupError(f"Step '{asking[0]}' is still waiting for an answer.")
        return Command(resume=answer)
    if snapshot.next:  # it failed or was interrupted: continue at that step
        return None
    return {"data": dict(job.result or {})}


def _failed(session: Session, job: Job, error: str) -> Job:
    session.rollback()  # undo the failing step's unfinished work
    failed = "the workflow"
    for row in job.steps:
        if row.status == StepStatus.RUNNING:
            row.status = StepStatus.FAILED
            row.finished_at = now()
            row.message = error[:MAX_MESSAGE]
            failed = f"step '{row.name}'"
    return fail_job(session, job, f"{failed[0].upper()}{failed[1:]} failed: {error}")


def _wait(session: Session, job: Job, rows: dict, asked: dict[str, Any]) -> Job:
    """Stop the job until someone answers. The checkpoint keeps the rest."""
    from app.services.audit_service import AuditService  # services import the job system

    asked_at = now()
    question = {
        "step": asked["step"],
        "question": asked["question"],
        "options": asked["options"],
        "default": asked["default"],
        "asked_at": asked_at.isoformat(),
        "deadline": (asked_at + timedelta(minutes=asked["timeout_minutes"])).isoformat(),
    }
    row = rows[asked["step"]]
    row.status = StepStatus.WAITING
    row.message = f"Waiting for an answer: {asked['question']}"[:MAX_MESSAGE]
    row.finished_at = None
    job.status = JobStatus.WAITING
    job.question = question
    job.heartbeat_at = asked_at
    AuditService(session, actor=WAITING_ACTOR).record(
        action="job.waiting", entity_type="job", entity_id=job.id, after=question
    )
    session.commit()
    return job
