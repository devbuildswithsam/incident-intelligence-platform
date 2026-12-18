"""Job type "embed_incident": keep one incident's similar-incidents profile current (OPS-41).

Payload: {"incident_id": 7}. One step:

    embed   build the incident's redacted profile from its current data and,
            if its hash changed, embed it and store it in knowledge_chunks

Queued by IncidentIndexService.queue_embed when an incident, its error
groups, its confirmed root cause or its validated resolution change (one
waiting job per incident at most). Building the profile from the current
data, not from the payload, means a job always embeds the latest version,
and an unchanged profile costs no embedding call. A provider error fails the
job; retry it (POST /api/jobs/{id}/retry) once the provider is back.
"""

from app.jobs.registry import JobContext, JobStepDef, JobType, register
from app.services.incident_index_service import JOB_TYPE, IncidentIndexService

NAME = JOB_TYPE


def embed(context: JobContext) -> str:
    incident_id = int(context.payload["incident_id"])
    outcome = IncidentIndexService(context.session).embed_incident(
        incident_id, job_id=context.job.id
    )
    context.state["embedded"] = outcome.embedded
    context.state["embedding_config_id"] = outcome.config.id
    if not outcome.embedded:
        return f"{outcome.external_ref}'s profile hasn't changed: nothing to embed."
    return (
        f"Embedded {outcome.external_ref}'s profile ({outcome.chars:,} characters) with "
        f"{outcome.config.provider}/{outcome.config.model} ({outcome.config.dimension} dimensions)."
    )


STEPS: tuple[JobStepDef, ...] = (JobStepDef("embed", embed),)

register(JobType(NAME, STEPS))
