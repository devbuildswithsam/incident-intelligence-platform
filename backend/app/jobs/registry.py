"""Job types: what each kind of job does, as an ordered list of named steps.

    register(JobType("parse_log_file", (JobStepDef("parse", parse_step),)))

A step is a plain function that gets a JobContext and returns an optional
message ("Parsed 1,210 entries"). Raising an exception fails the step and the
job; a retry starts again at that step, keeping the earlier steps' results
(stored in `context.state`).

A step may also have a `should_run` check (OPS-62, ADR 0014). The runner
calls it just before the step: it returns None to run the step, or the reason
to skip it ("Skipped: no parsed logs to analyse"). A skipped step is shown as
"skipped" with that reason, which is how a job adapts to its input without
changing its list of steps.

A step can **ask a person** (OPS-64): `raise Pause(question, options,
default)`. The job then waits (status "waiting", nothing runs) until
someone answers or the timeout picks the default. Then the step runs again
from its start, and `context.answer` holds the chosen option's id. So a
step that asks looks like:

    answer = context.answer
    if answer is None:
        raise Pause("Continue without the gateway logs?", [...], default="continue")
    ...use the answer...
"""

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models.job import Job, JobStep

MAX_MESSAGE = 500


@dataclass(frozen=True)
class Option:
    id: str  # what the answer sends back ("continue")
    label: str  # what the person reads ("Continue without them")


class Pause(Exception):  # noqa: N818  (a signal to the runner, not an error)
    """Raised by a step to stop the job until a person answers (OPS-64)."""

    def __init__(
        self, question: str, options: list[Option], default: str, timeout_minutes: int
    ) -> None:
        if default not in {option.id for option in options}:
            raise ValueError(f"The default answer {default!r} is not one of the options.")
        super().__init__(question)
        self.question = question
        self.options = options
        self.default = default  # chosen automatically when nobody answers in time
        self.timeout_minutes = timeout_minutes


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

    @property
    def answer(self) -> str | None:
        """The option a person (or the timeout) chose for this step, if any (OPS-64)."""
        given = self.state.get("answers", {}).get(self.step.name)
        return given["option"] if given else None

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
    should_run: SkipCheck | None = None


@dataclass(frozen=True)
class JobType:
    name: str
    steps: tuple[JobStepDef, ...]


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
