"""Evidence: resolve IDs, build the timeline and the evidence summary.

Loads the facts from the database and hands them to the pure builders in
app/evidence/. Nothing here is stored: the timeline and the summary are built
fresh on each request, so they always match the current data.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFoundError, RequestRejected
from app.evidence.ids import (
    DocumentChunkEvidence,
    GroupEvidence,
    IncidentEvidence,
    InvalidEvidenceId,
    LogEvidence,
    MarkerEvidence,
    ToolCallEvidence,
    log_evidence_id,
    parse_evidence_id,
)
from app.evidence.summary import (
    EvidenceSummary,
    GroupWithSamples,
    IncidentFacts,
    SampleLine,
    build_summary,
)
from app.evidence.timeline import (
    MAX_CHANGE_MARKERS,
    ChangeMarker,
    GroupFacts,
    IncidentTimes,
    ManualMarker,
    TimelineEvent,
    build_timeline,
    incident_anchor,
    nearest_changes,
)
from app.models.error_group import ErrorGroup
from app.models.incident import Incident
from app.models.investigation import Investigation
from app.models.log_entry import LogEntry
from app.models.log_file import LogFile
from app.models.mcp_tool_call import McpToolCall
from app.models.timeline_marker import TimelineMarker
from app.preprocessing.changes import CHANGE_KEYWORDS, is_change
from app.preprocessing.redaction import Redactor
from app.repositories.error_group_repository import ErrorGroupRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.log_entry_repository import LogEntryRepository
from app.repositories.log_file_repository import LogFileRepository
from app.repositories.timeline_marker_repository import TimelineMarkerRepository

TIMELINE_GROUPS = 10  # error groups shown in the timeline (by rank)
SUMMARY_GROUPS = 15  # error groups offered to the summary (it may fit fewer)
SAMPLES_PER_GROUP = 3
CHANGE_CANDIDATES = MAX_CHANGE_MARKERS * 25  # entries the SQL pre-filter may return


@dataclass
class ResolvedEvidence:
    evidence_id: str
    kind: str  # "log_entry", "error_group", "timeline_marker", "incident" or "tool_result"
    incident_id: int
    log_entry: LogEntry | None = None
    log_file: LogFile | None = None
    error_group: ErrorGroup | None = None
    marker: TimelineMarker | None = None
    tool_call: McpToolCall | None = None


class EvidenceService:
    def __init__(self, session: Session, summary_max_chars: int | None = None) -> None:
        self.session = session
        self.incidents = IncidentRepository(session)
        self.groups = ErrorGroupRepository(session)
        self.entries = LogEntryRepository(session)
        self.files = LogFileRepository(session)
        self.markers = TimelineMarkerRepository(session)
        self.summary_max_chars = summary_max_chars or get_settings().evidence_summary_max_chars

    # --- Resolving IDs -------------------------------------------------------------

    def resolve(self, evidence_id: str) -> ResolvedEvidence:
        """The record behind an evidence ID. 422 if malformed, 404 if unknown."""
        try:
            ref = parse_evidence_id(evidence_id)
        except InvalidEvidenceId as error:
            raise RequestRejected(422, str(error)) from error

        if isinstance(ref, DocumentChunkEvidence):
            # Knowledge base citations (OPS-40) belong to no incident; their text
            # is in GET /api/documents/{id}/chunks.
            raise RequestRejected(
                422,
                f"{ref} is a knowledge base citation, not incident evidence. "
                f"See GET /api/documents/{ref.document_id}/chunks.",
            )

        if isinstance(ref, IncidentEvidence):
            # A similar past incident (OPS-41): the evidence is the incident itself,
            # GET /api/incidents/{incident_id} (and its resolution) has the details.
            incident = self.incidents.get_by_ref(ref.external_ref)
            if incident is None:
                raise NotFoundError("Evidence", str(ref))
            return ResolvedEvidence(str(ref), "incident", incident.id)

        if isinstance(ref, ToolCallEvidence):
            # What an external MCP tool answered for an investigation (OPS-71).
            call = self.session.get(McpToolCall, ref.call_id)
            investigation = (
                self.session.get(Investigation, call.investigation_id)
                if call is not None and call.investigation_id is not None
                else None
            )
            if call is None or investigation is None:
                raise NotFoundError("Evidence", str(ref))
            return ResolvedEvidence(
                str(ref), "tool_result", investigation.incident_id, tool_call=call
            )

        if isinstance(ref, LogEvidence):
            log_file = self.files.get(ref.log_file_id)
            entry = self.entries.find_at_line(ref.log_file_id, ref.line_no) if log_file else None
            if log_file is None or entry is None:
                raise NotFoundError("Evidence", str(ref))
            return ResolvedEvidence(
                str(ref), "log_entry", log_file.incident_id, log_entry=entry, log_file=log_file
            )

        if isinstance(ref, MarkerEvidence):
            marker = self.markers.get(ref.marker_id)
            if marker is None:
                raise NotFoundError("Evidence", str(ref))
            return ResolvedEvidence(str(ref), "timeline_marker", marker.incident_id, marker=marker)

        assert isinstance(ref, GroupEvidence)
        group = self.groups.get_by_fingerprint(ref.incident_id, ref.fingerprint)
        if group is None:
            raise NotFoundError("Evidence", str(ref))
        return ResolvedEvidence(str(ref), "error_group", group.incident_id, error_group=group)

    def sample_evidence_ids(self, group: ErrorGroup) -> list[str]:
        """EV-LOG IDs of a group's sample entries."""
        entries = self.entries.get_many(group.sample_entry_ids)
        return [entries[i].evidence_id for i in group.sample_entry_ids if i in entries]

    # --- Timeline ------------------------------------------------------------------

    def timeline(self, incident_id: int) -> list[TimelineEvent]:
        incident = self._require_incident(incident_id)
        groups = self.groups.list_for_incident(incident_id, TIMELINE_GROUPS)
        return build_timeline(
            _times(incident),
            self._group_facts(groups),
            self._changes(incident),
            self._markers(incident_id),
        )

    # --- Evidence summary -------------------------------------------------------------

    def summary(self, incident_id: int, redactor: Redactor | None = None) -> EvidenceSummary:
        """The redacted evidence summary. Pass a `redactor` to keep using it
        afterwards (the second pass redacts its extra lines with the same one,
        so a placeholder like <EMAIL_1> means the same value everywhere)."""
        incident = self._require_incident(incident_id)
        groups = self.groups.list_for_incident(incident_id, SUMMARY_GROUPS)
        facts = self._group_facts(groups)
        timeline = build_timeline(
            _times(incident),
            facts[:TIMELINE_GROUPS],
            self._changes(incident),
            self._markers(incident_id),
            # Whole titles: build_summary redacts them first, then shortens (OPS-57).
            title_limit=None,
        )
        sample_ids = [i for g in groups for i in g.sample_entry_ids[:SAMPLES_PER_GROUP]]
        entries = self.entries.get_many(sample_ids)
        with_samples = [
            GroupWithSamples(
                fact,
                [
                    _sample(entries[i])
                    for i in group.sample_entry_ids[:SAMPLES_PER_GROUP]
                    if i in entries
                ],
            )
            for group, fact in zip(groups, facts, strict=True)
        ]
        return build_summary(
            _incident_facts(incident),
            timeline,
            with_samples,
            # One redactor: consistent placeholders in the pack.
            redactor or Redactor.from_settings(),
            self.summary_max_chars,
        )

    # --- Internals -------------------------------------------------------------------

    def _require_incident(self, incident_id: int) -> Incident:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        return incident

    def _group_facts(self, groups: list[ErrorGroup]) -> list[GroupFacts]:
        wanted = [g.sample_entry_ids[0] for g in groups if g.sample_entry_ids]
        wanted += [g.last_entry_id for g in groups if g.last_entry_id]
        entries = self.entries.get_many(wanted)

        def entry_id(entry_pk: int | None) -> str | None:
            entry = entries.get(entry_pk) if entry_pk else None
            return log_evidence_id(entry.log_file_id, entry.line_no) if entry else None

        return [
            GroupFacts(
                evidence_id=group.evidence_id,
                template=group.template,
                service=group.service,
                level=group.level.value if group.level else None,
                count=group.count,
                count_during=group.count_during,
                first_seen=group.first_seen,
                last_seen=group.last_seen,
                is_spike=group.is_spike,
                first_entry_id=entry_id(
                    group.sample_entry_ids[0] if group.sample_entry_ids else None
                ),
                last_entry_id=entry_id(group.last_entry_id),
            )
            for group in groups
        ]

    def _markers(self, incident_id: int) -> list[ManualMarker]:
        return [
            ManualMarker(
                marker.evidence_id,
                marker.time,
                marker.kind.value,
                marker.title,
                marker.details,
                marker.created_by,
            )
            for marker in self.markers.list_for_incident(incident_id)
        ]

    def change_markers(self, incident_id: int) -> list[ChangeMarker]:
        """The change markers found in the incident's logs (what the timeline shows)."""
        return self._changes(self._require_incident(incident_id))

    def _changes(self, incident: Incident) -> list[ChangeMarker]:
        """The MAX_CHANGE_MARKERS log changes nearest the incident start, in time order.

        The SQL filter is a cheap "contains" and fetches the candidates nearest
        the start first; the patterns decide. Fetch plenty: some candidates
        won't pass the patterns (a "start" or a "key" is often no change)."""
        anchor = incident_anchor(_times(incident))
        candidates = self.entries.change_candidates(
            incident.id, CHANGE_KEYWORDS, CHANGE_CANDIDATES, near=anchor
        )
        changes = [
            ChangeMarker(
                log_evidence_id(entry.log_file_id, entry.line_no),
                entry.timestamp,
                entry.message,
                entry.service,
            )
            for entry in candidates
            if entry.timestamp is not None and is_change(entry.message)
        ]
        return nearest_changes(changes, anchor)


def _times(incident: Incident) -> IncidentTimes:
    return IncidentTimes(incident.started_at, incident.detected_at, incident.resolved_at)


def _incident_facts(incident: Incident) -> IncidentFacts:
    return IncidentFacts(
        id=incident.id,
        title=incident.title,
        description=incident.description,
        priority=incident.priority.value,
        status=incident.status.value,
        category=incident.category.value,
        affected_system=incident.affected_system,
        environment=incident.environment.value,
        times=_times(incident),
    )


def _sample(entry: LogEntry) -> SampleLine:
    exception = entry.stack_trace.split("\n", 1)[0] if entry.stack_trace else None
    return SampleLine(
        evidence_id=log_evidence_id(entry.log_file_id, entry.line_no),
        time=entry.timestamp,
        level=entry.level.value if entry.level else None,
        service=entry.service,
        message=entry.message,
        exception=exception,
    )
