"""Job type "demo": a slow job for trying the job system by hand.

Payload: {"seconds": 3, "fail_at": "work"}. Three steps (prepare, work,
finish), each taking `seconds` and reporting progress every second.
`fail_at` makes that step fail on the job's first attempt only, so a retry
succeeds. Created with `python -m app.scripts.demo_job`.
"""

import time

from app.jobs.registry import JobContext, JobStepDef, JobType, register

NAME = "demo"
STEPS = ("prepare", "work", "finish")
MAX_SECONDS = 60


def _step(name: str):
    def run(context: JobContext) -> str:
        seconds = min(float(context.payload.get("seconds", 1)), MAX_SECONDS)
        waited = 0.0
        while waited < seconds:
            context.progress(f"{name}: {waited:.0f} of {seconds:g} s")
            pause = min(1.0, seconds - waited)
            time.sleep(pause)
            waited += pause
        if context.payload.get("fail_at") == name and context.job.attempts == 1:
            raise RuntimeError(f"Forced failure in '{name}' (first attempt only)")
        context.state[name] = "done"
        return f"{name}: finished after {seconds:g} s"

    return run


register(JobType(NAME, tuple(JobStepDef(name, _step(name)) for name in STEPS)))
