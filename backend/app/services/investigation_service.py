"""Starting and reading AI investigations (OPS-28, ADR 0008).

`start` saves an Investigation, records it in the audit log and queues the
"investigation" background job. The job (app/jobs/types/investigation.py)
does the work and saves the validated RCA report.

Only one investigation per incident may be queued, running or waiting at a
time: starting a second one meanwhile is answered with 409.

`answer` (OPS-64) resumes an investigation that is waiting for the engineer.
Reading investigations first gives the default answer to questions past
their deadline, so a question never hangs even without a worker running.
"""

from sqlalchemy.orm import Session

from app.ai.prompts import current_rca_prompt
from app.core.config import get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.core.permissions import Permission, current_principal
from app.guardrails.service import limit_ai_use
from app.jobs.types import investigation as investigation_job
from app.jobs.types import investigation_multi
from app.models.investigation import Investigation
from app.repositories.incident_repository import IncidentRepository
from app.repositories.investigation_repository import InvestigationRepository
from app.services.audit_service import AuditService
from app.services.authorization import authorize
from app.services.job_service import JobService

ENTITY = "investigation"
# AGENT_MODE → the job that runs the investigation (IIAPP-7).
JOB_TYPES = {"single": investigation_job.NAME, "multi": investigation_multi.NAME}


class InvestigationService:
    def __init__(self, session: Session, audit: AuditService | None = None) -> None:
        self.session = session
        self.incidents = IncidentRepository(session)
        self.investigations = InvestigationRepository(session)
        self.audit = audit or AuditService(session)

    def start(
        self,
        incident_id: int,
        prompt_version: str | None = None,
        agent_mode: str | None = None,
    ) -> Investigation:
        """Queue an investigation. `prompt_version` (default: RCA_PROMPT_VERSION) and
        `agent_mode` (default: AGENT_MODE) are only chosen by the evaluation
        runner; the API always uses the settings."""
        authorize(self.session, Permission.INVESTIGATION_RUN, "start an investigation")
        limit_ai_use(self.session, "investigation")  # per-user AI rate limit (IIAPP-8)
        version = prompt_version or current_rca_prompt().VERSION
        if version not in investigation_job.PROMPTS:
            raise RequestRejected(422, f"Unknown prompt version {version!r}.")
        mode = agent_mode or get_settings().agent_mode
        if mode not in JOB_TYPES:
            raise RequestRejected(422, f"Unknown agent mode {mode!r}.")
        self._require_incident(incident_id)
        running = self.investigations.active_for_incident(incident_id)
        if running is not None:
            raise RequestRejected(
                409,
                f"Investigation {running.id} of this incident is still running "
                "or waiting for an answer. Finish it first.",
            )
        investigation = self.investigations.add(
            Investigation(
                incident_id=incident_id,
                # Until users log in, the configured default actor started it.
                created_by=self.audit.actor,
                prompt_version=version,
                agent_mode=mode,
            )
        )
        self.session.flush()
        self.audit.record(
            action="investigation.started",
            entity_type=ENTITY,
            entity_id=investigation.id,
            after={
                "incident_id": incident_id,
                "prompt_version": investigation.prompt_version,
                "agent_mode": mode,
            },
        )
        self.session.commit()

        # Queue the job (with JOB_EXECUTION=inline it runs right here).
        # The job acts for whoever started it: it keeps their permissions (an
        # API token's scopes included), so its agents never get more (IIAPP-7).
        payload: dict = {"investigation_id": investigation.id}
        principal = current_principal()
        if principal is not None:
            payload["permissions"] = sorted(principal.permissions)
        job = JobService(self.session, self.audit).enqueue(JOB_TYPES[mode], payload, incident_id)
        investigation = self.get(investigation.id)
        investigation.job_id = job.id
        self.session.commit()
        return investigation

    def answer(self, investigation_id: int, option: str) -> Investigation:
        """The engineer's answer to the waiting investigation's question (OPS-64).
        The job continues (now, inline; or by the worker). Audited."""
        authorize(self.session, Permission.INVESTIGATION_RUN, "answer an investigation")
        investigation = self.get(investigation_id)
        principal = current_principal()
        if principal is not None and investigation.created_by != principal.name:
            # Object level (IIAPP-6): someone else's investigation needs a lead.
            authorize(
                self.session, Permission.INVESTIGATION_MANAGE, "answer someone else's investigation"
            )
        if investigation.job_id is None:
            raise RequestRejected(409, "This investigation has no job to answer.")
        self.audit.record(
            action="investigation.answered",
            entity_type=ENTITY,
            entity_id=investigation.id,
            after={"incident_id": investigation.incident_id, "answer": option},
        )
        JobService(self.session, self.audit).answer(investigation.job_id, option)
        self.session.expire_all()  # the job ran (inline) in this session: read it fresh
        return self.get(investigation_id)

    def list_for_incident(self, incident_id: int) -> list[Investigation]:
        self._require_incident(incident_id)
        self._expire_questions()
        return self.investigations.list_for_incident(incident_id)

    def get(self, investigation_id: int) -> Investigation:
        self._expire_questions()
        investigation = self.investigations.get(investigation_id)
        if investigation is None:
            raise NotFoundError("Investigation", investigation_id)
        return investigation

    def _expire_questions(self) -> None:
        """Default answers for questions past their deadline (the worker does this
        too; here it also happens with JOB_EXECUTION=inline and no worker)."""
        JobService(self.session).expire_questions()

    def _require_incident(self, incident_id: int) -> None:
        if self.incidents.get(incident_id) is None:
            raise NotFoundError("Incident", incident_id)
