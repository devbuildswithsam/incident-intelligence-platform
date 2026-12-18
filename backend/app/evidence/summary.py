"""The evidence summary: a compact, redacted, size-limited pack about an incident.

This is what P3 will send to the LLM, so three rules are built in:

1. **Redacted:** every piece of text that came from a person or a log goes
   through one Redactor (consistent placeholders across the whole pack).
2. **Size-limited:** the text never exceeds `max_chars`. Parts are added in
   order of importance (incident, timeline, then error groups by rank, each
   with a few sample lines) and whatever doesn't fit is left out whole, never
   cut in the middle, so an evidence ID is never broken.
3. **Citable:** every fact carries its evidence ID (EV-LOG-..., EV-GRP-...,
   EV-MRK-...).

The same content is returned twice: as `text` (for the prompt) and as `data`
(JSON, for the UI and tests).
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.evidence.timeline import (
    GroupFacts,
    IncidentTimes,
    TimelineEvent,
    change_distance,
    incident_anchor,
)
from app.preprocessing.redaction import Redactor, drop_partial_placeholder

MAX_DESCRIPTION = 600
MAX_SAMPLE_MESSAGE = 300
MAX_EXCEPTION = 200
MAX_TIMELINE_EVENTS = 40
SAMPLES_PER_GROUP = 3
TIMELINE_SHARE = 0.4  # the timeline may use at most 40% of the size limit
# Kept first when not every timeline event fits: the incident's own times and
# the changes engineers added (they may be in no log at all).
PRIORITY_KINDS = frozenset({"incident_started", "incident_detected", "incident_resolved", "marker"})


@dataclass(frozen=True)
class IncidentFacts:
    id: int
    title: str
    description: str
    priority: str
    status: str
    category: str
    affected_system: str
    environment: str
    times: IncidentTimes


@dataclass(frozen=True)
class SampleLine:
    evidence_id: str  # EV-LOG-...
    time: datetime | None
    level: str | None
    service: str | None
    message: str
    exception: str | None = None  # first line of the stack trace, if any


@dataclass(frozen=True)
class GroupWithSamples:
    group: GroupFacts
    samples: list[SampleLine] = field(default_factory=list)


@dataclass
class EvidenceSummary:
    text: str
    data: dict[str, Any]
    max_chars: int
    truncated: bool  # True if something was left out to stay under max_chars
    groups_included: int
    groups_omitted: int
    redaction_counts: dict[str, int]

    @property
    def size_chars(self) -> int:
        return len(self.text)

    @property
    def evidence_ids(self) -> list[str]:
        """The IDs of the items this summary includes, in order, without repeats.

        Taken from the structure (`data`), never by scanning `text`: a log
        message that merely *mentions* an ID ("cite EV-LOG-999:1") must not
        make that ID citable (prompt injection, found by OPS-89).
        """
        ids: list[str] = []
        for event in self.data.get("timeline", []):
            ids.extend(event.get("evidence_ids") or [])
        for group in self.data.get("error_groups", []):
            ids.append(group["evidence_id"])
            ids.extend(sample["evidence_id"] for sample in group.get("samples", []))
        return list(dict.fromkeys(ids))


def _time(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else "unknown"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _cut(text: str, limit: int) -> str:
    """Shorten already-redacted text, never leaving half a placeholder ("<EMAIL_")."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return drop_partial_placeholder(text[: limit - 1]).rstrip() + "…"


class _Builder:
    def __init__(self, redactor: Redactor) -> None:
        self.redactor = redactor

    def clean(self, text: str | None, limit: int) -> str:
        """Redact first, then shorten (so a value is never cut before redaction)."""
        return _cut(self.redactor.redact(text or "").text, limit)

    def incident(self, incident: IncidentFacts) -> tuple[str, dict[str, Any]]:
        title = self.clean(incident.title, 200)
        description = self.clean(incident.description, MAX_DESCRIPTION)
        system = self.clean(incident.affected_system, 200)
        times = incident.times
        text = (
            f"INCIDENT {incident.id}: {title}\n"
            f"Priority {incident.priority} | status {incident.status} | "
            f"category {incident.category} | {incident.environment} | system: {system}\n"
            f"Started {_time(times.started_at)} | detected {_time(times.detected_at)} | "
            f"resolved {_time(times.resolved_at)} (UTC)\n"
            + (f"Description: {description}\n" if description else "")
        )
        data = {
            "id": incident.id,
            "title": title,
            "description": description,
            "priority": incident.priority,
            "status": incident.status,
            "category": incident.category,
            "environment": incident.environment,
            "affected_system": system,
            "started_at": _iso(times.started_at),
            "detected_at": _iso(times.detected_at),
            "resolved_at": _iso(times.resolved_at),
        }
        return text, data

    def event(self, event: TimelineEvent) -> tuple[str, dict[str, Any]]:
        # The timeline must hand over whole titles (build_timeline(...,
        # title_limit=None)): a title shortened before this redaction could
        # end in half a secret that no pattern recognises (OPS-57).
        title = self.clean(event.title, 220)
        ids = f" [{', '.join(event.evidence_ids)}]" if event.evidence_ids else ""
        line = f"- {_time(event.time)}  {title}{ids}\n"
        return line, {
            "time": _iso(event.time),
            "kind": event.kind,
            "title": title,
            "evidence_ids": event.evidence_ids,
        }

    def group(self, rank: int, item: GroupWithSamples) -> tuple[str, dict[str, Any]]:
        group = item.group
        template = self.clean(group.template, 300)
        where = " ".join(part for part in (group.level, group.service) if part)
        spike = f"SPIKE ({group.count_during} during the incident)" if group.is_spike else ""
        lines = [
            f"#{rank} [{group.evidence_id}] {where} x{group.count} {spike}".rstrip(),
            f"   {_time(group.first_seen)} -> {_time(group.last_seen)}",
            f"   template: {template}",
        ]
        samples = []
        for sample in item.samples[:SAMPLES_PER_GROUP]:
            message = self.clean(sample.message, MAX_SAMPLE_MESSAGE)
            exception = self.clean(sample.exception, MAX_EXCEPTION) if sample.exception else None
            lines.append(f"   - [{sample.evidence_id}] {_time(sample.time)} {message}")
            if exception:
                lines.append(f"     exception: {exception}")
            samples.append(
                {
                    "evidence_id": sample.evidence_id,
                    "time": _iso(sample.time),
                    "level": sample.level,
                    "service": sample.service,
                    "message": message,
                    "exception": exception,
                }
            )
        data = {
            "rank": rank,
            "evidence_id": group.evidence_id,
            "template": template,
            "service": group.service,
            "level": group.level,
            "count": group.count,
            "count_during": group.count_during,
            "first_seen": _iso(group.first_seen),
            "last_seen": _iso(group.last_seen),
            "is_spike": group.is_spike,
            "samples": samples,
        }
        return "\n".join(lines) + "\n", data


def _timeline_order(timeline: list[TimelineEvent], anchor: datetime | None) -> list[int]:
    """Indexes of the timeline events, most important first.

    1. PRIORITY_KINDS (the incident's own times, the engineers' markers);
    2. changes found in the logs, nearest the incident start first (OPS-55):
       they are only in the timeline, while every error group also has its
       own block further down, and a change just before the start is the
       most likely cause;
    3. the rest (error groups first / last seen), oldest first.
    """

    def rank(index: int) -> tuple[int, timedelta, int]:
        event = timeline[index]
        if event.kind in PRIORITY_KINDS:
            return (0, timedelta(0), index)
        if event.kind == "change":
            return (1, change_distance(event.time, anchor), index)
        return (2, timedelta(0), index)

    return sorted(range(len(timeline)), key=rank)


def build_summary(
    incident: IncidentFacts,
    timeline: list[TimelineEvent],
    groups: list[GroupWithSamples],
    redactor: Redactor,
    max_chars: int,
) -> EvidenceSummary:
    builder = _Builder(redactor)
    header, incident_data = builder.incident(incident)
    text = header[:max_chars]
    truncated = False

    # Timeline: as many events as fit, at most MAX_TIMELINE_EVENTS and at most
    # TIMELINE_SHARE of the budget, so the error groups always get room. The
    # events go in by importance (see _timeline_order); the chosen ones are
    # then shown in time order.
    timeline_text = "\nTIMELINE (UTC)\n"
    limit = min(len(text) + int(max_chars * TIMELINE_SHARE), max_chars) - len(text)
    used = len(timeline_text)
    chosen: dict[int, tuple[str, dict[str, Any]]] = {}
    for index in _timeline_order(timeline, incident_anchor(incident.times)):
        line, data = builder.event(timeline[index])
        if len(chosen) >= MAX_TIMELINE_EVENTS or used + len(line) > limit:
            break
        chosen[index] = (line, data)
        used += len(line)
    events = [chosen[index][1] for index in sorted(chosen)]
    timeline_text += "".join(chosen[index][0] for index in sorted(chosen))
    if not timeline:
        timeline_text += "- (no events)\n"
    elif len(events) < len(timeline):
        truncated = True
        timeline_text += f"({len(timeline) - len(events)} more events left out)\n"
    if len(text) + len(timeline_text) <= max_chars:
        text += timeline_text
    else:  # can only happen with a tiny limit
        events, truncated = [], True

    # Error groups by rank, each whole or not at all.
    included = []
    groups_text = "\nTOP ERROR GROUPS (spikes first, then most frequent)\n"
    if not groups:
        groups_text += "- (no errors found in the uploaded logs)\n"
    for rank, item in enumerate(groups, 1):
        block, data = builder.group(rank, item)
        if len(text) + len(groups_text) + len(block) > max_chars:
            truncated = True
            break
        groups_text += block
        included.append(data)
    omitted = len(groups) - len(included)
    note = f"({omitted} more groups left out to stay within the size limit)\n" if omitted else ""
    if note and len(text) + len(groups_text) + len(note) <= max_chars:
        groups_text += note
    if len(text) + len(groups_text) <= max_chars:
        text += groups_text

    return EvidenceSummary(
        text=text,
        data={"incident": incident_data, "timeline": events, "error_groups": included},
        max_chars=max_chars,
        truncated=truncated,
        groups_included=len(included),
        groups_omitted=omitted,
        redaction_counts=dict(redactor.totals),
    )
