"""The incident timeline: what happened when, each event with its evidence IDs.

Built from facts we already have (no AI involved):

- the incident's own times: started, detected, resolved
- for each top error group: when it first appeared (marked as a spike if it
  is one) and, for spikes, when it was last seen (the errors stopped)
- change markers found in the logs (app/preprocessing/changes.py): deployments,
  version starts, restarts, config and setting changes, scaling, migrations,
  key and certificate rotation. The ones nearest the incident start are kept.
- markers engineers added (deployments, config changes that may not be in the
  logs at all), each with its own evidence ID (EV-MRK-<id>)

Events are sorted by time. Each one lists the IDs that prove it, so nothing
in the timeline has to be taken on trust.

Titles are built from log text, which may hold secrets and personal data.
The timeline API shows them as they are, like the log viewer (engineers may
see the originals), shortened to MAX_TITLE_LENGTH. The evidence summary asks
for the full titles (`title_limit=None`) because it must **redact first, then
shorten** (OPS-57): a secret cut in half before redaction may no longer match
its pattern, and its visible half would reach the pack and the LLM.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.preprocessing.redaction import drop_partial_placeholder

# Which log messages announce a change: app/preprocessing/changes.py (OPS-55).
MAX_CHANGE_MARKERS = 20
# A change after the incident started counts as this many times further away
# than one before it: a change before the start can cause the incident, one
# after it is more often a reaction to it (a restart, a rollback).
AFTER_START_WEIGHT = 2
MAX_TITLE_LENGTH = 200

# Order of events that happen at the same moment.
KIND_ORDER = {
    "incident_started": 0,
    "incident_detected": 1,
    "marker": 2,
    "change": 3,
    "error_first_seen": 4,
    "error_last_seen": 5,
    "incident_resolved": 6,
}
MARKER_LABELS = {"deployment": "Deployment", "config_change": "Config change", "other": "Change"}


@dataclass(frozen=True)
class TimelineEvent:
    time: datetime
    kind: str  # one of KIND_ORDER
    title: str
    evidence_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IncidentTimes:
    started_at: datetime | None
    detected_at: datetime | None
    resolved_at: datetime | None


@dataclass(frozen=True)
class GroupFacts:
    """The parts of an error group the timeline needs."""

    evidence_id: str
    template: str
    service: str | None
    level: str | None
    count: int
    count_during: int
    first_seen: datetime | None
    last_seen: datetime | None
    is_spike: bool
    first_entry_id: str | None  # EV-LOG-... of the first sample entry
    last_entry_id: str | None = None


@dataclass(frozen=True)
class ChangeMarker:
    evidence_id: str  # EV-LOG-...
    time: datetime
    message: str
    service: str | None = None


@dataclass(frozen=True)
class ManualMarker:
    """A change an engineer added (a timeline_markers row)."""

    evidence_id: str  # EV-MRK-...
    time: datetime
    kind: str  # deployment, config_change or other
    title: str
    details: str | None
    created_by: str


def change_distance(time: datetime, anchor: datetime | None) -> timedelta:
    """How far a change is from the incident start, for ranking (smaller = more relevant).

    Without a start time every change is equally near (zero), so ties keep
    their time order."""
    if anchor is None:
        return timedelta(0)
    if time <= anchor:
        return anchor - time
    return (time - anchor) * AFTER_START_WEIGHT


def nearest_changes(
    changes: list[ChangeMarker], anchor: datetime | None, limit: int = MAX_CHANGE_MARKERS
) -> list[ChangeMarker]:
    """The `limit` changes nearest the incident start, in time order."""
    ranked = sorted(changes, key=lambda change: (change_distance(change.time, anchor), change.time))
    return sorted(ranked[:limit], key=lambda change: change.time)


def incident_anchor(incident: IncidentTimes) -> datetime | None:
    """The moment changes are ranked against: the start, else the detection time."""
    return incident.started_at or incident.detected_at


def short_title(text: str, limit: int | None = MAX_TITLE_LENGTH) -> str:
    """Whitespace squeezed; cut to `limit` characters with "…" (None: never cut).

    Never ends in half a placeholder ("<EMAIL_"), in case the text was
    redacted before."""
    text = " ".join(text.split())
    if limit is None or len(text) <= limit:
        return text
    return drop_partial_placeholder(text[: limit - 1]).rstrip() + "…"


def _where(group: GroupFacts) -> str:
    parts = [part for part in (group.level, group.service) if part]
    return f" ({', '.join(parts)})" if parts else ""


def build_timeline(
    incident: IncidentTimes,
    groups: list[GroupFacts],
    changes: list[ChangeMarker],
    markers: list[ManualMarker] | None = None,
    title_limit: int | None = MAX_TITLE_LENGTH,
) -> list[TimelineEvent]:
    """All events, sorted by time (then by KIND_ORDER).

    Titles are shortened to `title_limit`. Pass None to keep them whole, when
    the caller redacts them and shortens them itself (the evidence summary)."""
    events: list[TimelineEvent] = []

    def _short(text: str) -> str:
        return short_title(text, title_limit)

    for kind, time, title in (
        ("incident_started", incident.started_at, "Incident started"),
        ("incident_detected", incident.detected_at, "Incident detected"),
        ("incident_resolved", incident.resolved_at, "Incident resolved"),
    ):
        if time is not None:
            events.append(TimelineEvent(time, kind, title))

    for group in groups:
        ids = [group.evidence_id, *([group.first_entry_id] if group.first_entry_id else [])]
        if group.first_seen is not None:
            spike = f", spike: {group.count_during} during the incident" if group.is_spike else ""
            title = f"First: {group.template}{_where(group)} [{group.count}x{spike}]"
            events.append(TimelineEvent(group.first_seen, "error_first_seen", _short(title), ids))
        # For spikes, when they stopped is part of the story (recovery).
        if group.is_spike and group.last_seen is not None and group.last_seen != group.first_seen:
            last_ids = [group.evidence_id, *([group.last_entry_id] if group.last_entry_id else [])]
            title = f"Last: {group.template}{_where(group)}"
            events.append(
                TimelineEvent(group.last_seen, "error_last_seen", _short(title), last_ids)
            )

    for change in nearest_changes(changes, incident_anchor(incident)):
        where = f" ({change.service})" if change.service else ""
        title = f"Change: {change.message}{where}"
        events.append(TimelineEvent(change.time, "change", _short(title), [change.evidence_id]))

    for marker in markers or []:
        label = MARKER_LABELS.get(marker.kind, "Change")
        details = f" - {marker.details}" if marker.details else ""
        title = f"{label}: {marker.title}{details} (added by {marker.created_by})"
        events.append(TimelineEvent(marker.time, "marker", _short(title), [marker.evidence_id]))

    return sorted(events, key=lambda event: (event.time, KIND_ORDER[event.kind]))
