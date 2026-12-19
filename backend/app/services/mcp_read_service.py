"""What Incident Intelligence's own MCP server tells other AI clients (OPS-68, ADR 0015).

Read-only by construction:

- It only calls read methods of existing services and repositories. It never
  calls `InvestigationService.get` either, because reading a waiting
  investigation there can answer an expired question (OPS-64), which is a
  write.
- Every result goes through the redactor **as a whole** before it leaves:
  incident text, log templates, the report, document passages. One redactor
  per answer, so <EMAIL_1> means the same person everywhere in it. Nothing
  unredacted leaves Incident Intelligence through MCP.

The results are plain dicts (JSON), shaped for a model to read: short field
names, evidence IDs it can pass back to `evidence`, and no internal noise.
"""

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.evidence.ids import DocumentChunkEvidence, InvalidEvidenceId, parse_evidence_id
from app.models.incident import Incident
from app.models.knowledge import KnowledgeChunk, KnowledgeSourceType
from app.preprocessing.redaction import Redactor
from app.repositories.feedback_repository import FeedbackRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.investigation_repository import InvestigationRepository
from app.repositories.knowledge_repository import KnowledgeRepository
from app.repositories.root_cause_repository import RootCauseRepository
from app.schemas.incident import IncidentListParams
from app.services.error_grouping_service import ErrorGroupingService
from app.services.evidence_service import EvidenceService
from app.services.incident_service import IncidentService
from app.services.knowledge_search_service import KnowledgeSearchService

MAX_INCIDENTS = 50
MAX_GROUPS = 10
MAX_TIMELINE = 40
MAX_HITS = 10
MAX_TEXT = 2000


def _time(value) -> str | None:
    return value.isoformat() if value else None


def _cut(text: str | None, limit: int = MAX_TEXT) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def incident_brief(incident: Incident) -> dict[str, Any]:
    return {
        "ref": incident.external_ref,
        "title": incident.title,
        "status": incident.status.value,
        "priority": incident.priority.value,
        "category": incident.category.value,
        "affected_system": incident.affected_system,
        "environment": incident.environment.value,
        "started_at": _time(incident.started_at),
        "resolved_at": _time(incident.resolved_at),
    }


class McpReadService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.incidents = IncidentRepository(session)

    # --- tools ----------------------------------------------------------------------

    def search_incidents(
        self,
        query: str | None = None,
        status: list[str] | None = None,
        priority: list[str] | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        try:
            params = IncidentListParams(
                q=query or None,
                status=status or [],
                priority=priority or [],
                page_size=max(1, min(limit, MAX_INCIDENTS)),
            )
        except ValueError as error:  # an unknown status or priority
            raise RequestRejected(422, _first_error(error)) from error
        found, total = IncidentService(self.session).search(params)
        return self._redacted(
            {"total": total, "incidents": [incident_brief(incident) for incident in found]}
        )

    def get_incident(self, ref: str) -> dict[str, Any]:
        incident = self._incident(ref)
        groups = ErrorGroupingService(self.session)
        top = groups.list_for_incident(incident.id, MAX_GROUPS)
        samples = groups.sample_evidence_ids(top)
        timeline = EvidenceService(self.session).timeline(incident.id)[:MAX_TIMELINE]
        result = {
            **incident_brief(incident),
            "description": _cut(incident.description),
            "detected_at": _time(incident.detected_at),
            "error_groups": [
                {
                    "evidence_id": group.evidence_id,
                    "template": _cut(group.template, 300),
                    "service": group.service,
                    "level": group.level.value if group.level else None,
                    "count": group.count,
                    "spike": group.is_spike,
                    "first_seen": _time(group.first_seen),
                    "last_seen": _time(group.last_seen),
                    "samples": samples[group.id],
                }
                for group in top
            ],
            "timeline": [
                {
                    "time": _time(event.time),
                    "kind": event.kind,
                    "title": _cut(event.title, 300),
                    "evidence_ids": event.evidence_ids,
                }
                for event in timeline
            ],
            "latest_report": self._latest_report(incident.id),
            "root_causes": [
                {
                    "title": cause.title,
                    "status": cause.status.value,
                    "source": cause.source.value,
                    "confidence": cause.confidence,
                    "evidence_ids": cause.evidence_ids,
                    "note": cause.status_note,
                }
                for cause in RootCauseRepository(self.session).list_for_incident(incident.id)
            ],
            "validated_resolution": self._resolution(incident.id),
        }
        return self._redacted(result)

    def search_knowledge(self, query: str, limit: int = 5) -> dict[str, Any]:
        outcome = KnowledgeSearchService(self.session, make_llm=_no_model).search(
            query, top_k=max(1, min(limit, MAX_HITS))
        )
        return self._redacted(
            {
                "status": outcome.status.value,
                "message": outcome.message,
                "passages": [
                    {
                        "evidence_id": hit.evidence_id,
                        "document": hit.document.title,
                        "where": hit.where,
                        "score": hit.score,
                        "text": _cut(hit.chunk.text, 1200),
                    }
                    for hit in outcome.relevant
                ],
            }
        )

    def evidence(self, evidence_id: str) -> dict[str, Any]:
        """The text behind an evidence ID from an incident or a report."""
        try:
            ref = parse_evidence_id(evidence_id.strip())
        except InvalidEvidenceId as error:
            raise RequestRejected(422, str(error)) from error
        if isinstance(ref, DocumentChunkEvidence):
            chunk = self._document_chunk(ref.document_id, ref.chunk_index)
            if chunk is None:
                raise NotFoundError("Evidence", str(ref))
            return self._redacted(
                {"evidence_id": str(ref), "kind": "document_passage", "text": _cut(chunk.text)}
            )
        found = EvidenceService(self.session).resolve(str(ref))
        result: dict[str, Any] = {"evidence_id": found.evidence_id, "kind": found.kind}
        incident = self.incidents.get(found.incident_id)
        result["incident"] = incident.external_ref if incident else None
        if found.log_entry is not None:
            entry = found.log_entry
            result.update(
                file=found.log_file.original_name if found.log_file else None,
                line=entry.line_no,
                time=_time(entry.timestamp),
                level=entry.level.value if entry.level else None,
                service=entry.service,
                message=_cut(entry.message),
                stack_trace=_cut(entry.stack_trace, 1500) if entry.stack_trace else None,
            )
        elif found.error_group is not None:
            group = found.error_group
            result.update(template=_cut(group.template), count=group.count, spike=group.is_spike)
        elif found.tool_call is not None:
            call = found.tool_call
            result.update(
                server=call.server, tool=call.tool, arguments=call.arguments, text=call.result
            )
        elif found.marker is not None:
            marker = found.marker
            result.update(
                title=marker.title,
                kind_of_change=marker.kind.value,
                time=_time(marker.time),
                details=_cut(marker.details),
            )
        return self._redacted(result)

    # --- helpers --------------------------------------------------------------------

    def _incident(self, ref: str) -> Incident:
        text = ref.strip()
        incident = (
            self.incidents.get(int(text)) if text.isdigit() else self.incidents.get_by_ref(text)
        )
        if incident is None:
            raise NotFoundError("Incident", text)
        return incident

    def _document_chunk(self, document_id: int, chunk_index: int) -> KnowledgeChunk | None:
        knowledge = KnowledgeRepository(self.session)
        config = knowledge.active_config()
        if config is None:
            return None
        chunks = knowledge.chunks(config.id, KnowledgeSourceType.DOCUMENT, document_id)
        return next((chunk for chunk in chunks if chunk.chunk_index == chunk_index), None)

    def _latest_report(self, incident_id: int) -> dict[str, Any] | None:
        for investigation in InvestigationRepository(self.session).list_for_incident(incident_id):
            report = investigation.report
            if report is None:
                continue
            content = report.content
            return {
                "investigation": investigation.id,
                "created_at": _time(report.created_at),
                "model": f"{report.provider} / {report.model}",
                "citation_score": report.citation_score,
                "summary": content.get("summary"),
                "findings": content.get("findings", []),
                "suspected_causes": content.get("suspected_causes", []),
                "missing_evidence": content.get("missing_evidence", []),
                "recommended_checks": content.get("recommended_checks", []),
            }
        return None

    def _resolution(self, incident_id: int) -> str | None:
        resolution = FeedbackRepository(self.session).resolution_for_incident(incident_id)
        return resolution.text if resolution else None

    @staticmethod
    def _redacted(value: dict[str, Any]) -> dict[str, Any]:
        return Redactor.from_settings(get_settings()).redact_value(value)


def _no_model():
    """Search only embeds the query; MCP never makes Incident Intelligence ask a model."""
    raise RuntimeError("The MCP server doesn't call language models.")


def _first_error(error: ValueError) -> str:
    errors = getattr(error, "errors", None)
    if callable(errors):
        first = errors()[0]
        where = ".".join(str(part) for part in first.get("loc", ()))
        return f"{where}: {first.get('msg')}"
    return str(error)
