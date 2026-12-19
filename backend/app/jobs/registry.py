"""Job types: what each kind of job does, as an ordered list of named steps.

    register(JobType("parse_log_file", (JobStepDef("parse", parse_step),)))

A step is a plain function that gets a JobContext and returns an optional
message ("Parsed 1,210 entries"). Raising an exception fails the step and the
job; a retry starts again at that step, keeping the earlier steps' results
(stored in `context.state`).

A job type can instead run as a **LangGraph workflow** (IIAPP-5, ADR 0025):
`JobType(name, steps, run=...)`. The steps are then the graph's nodes, shown
the same way, and `run` decides which of them run, may stop to ask a person
(LangGraph `interrupt`) and keeps the state in a checkpoint
(app/workflows/graph_runner.py). The investigation is one.
"""

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models.job import Job, JobStep

MAX_MESSAGE = 500


@dataclass
class JobContext:
    session: Session
    job: Job
    step: JobStep
    # Results shared between steps, saved after each successful step (as the
    # job's `result`), so a retried job still has its earlier steps' output.
    # Keep it JSON-friendly: numbers, text, lists and dicts.
    state: dict[str, Any]

    @property
    def payload(self) -> dict[str, Any]:
        return self.job.payload

    def progress(self, message: str) -> None:
        """Show progress for the current step ("Parsing line 40,000"). Commits."""
        self.step.message = message[:MAX_MESSAGE]
        self.job.heartbeat_at = datetime.now(UTC)
        self.session.commit()


StepFunction = Callable[[JobContext], str | None]
# Returns None to run the step, or why it's skipped. May write context.state.
SkipCheck = Callable[[JobContext], str | None]


@dataclass(frozen=True)
class JobStepDef:
    name: str
    run: StepFunction


@dataclass(frozen=True)
class JobType:
    name: str
    steps: tuple[JobStepDef, ...]
    # Runs the whole job instead of the step-by-step loop (a LangGraph workflow).
    run: Callable[[Session, Job], Job] | None = None


class UnknownJobType(LookupError):
    pass


_TYPES: dict[str, JobType] = {}


def register(job_type: JobType) -> JobType:
    if not job_type.steps:
        raise ValueError(f"Job type '{job_type.name}' has no steps.")
    _TYPES[job_type.name] = job_type
    return job_type


def get_job_type(name: str) -> JobType:
    # The job types register themselves when their module is imported.
    importlib.import_module("app.jobs.types")
    try:
        return _TYPES[name]
    except KeyError:
        raise UnknownJobType(f"Unknown job type '{name}'.") from None
