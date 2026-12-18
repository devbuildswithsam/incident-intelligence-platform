"""Error grouping: many log entries -> a short, ranked list of distinct problems.

Pure Python (no database), so the rules are easy to test and explain:

1. Which entries count: WARN, ERROR and FATAL. Entries without a level (much
   of syslog) count only if the message contains an error word, such as
   "failed", "timeout" or "no space".
2. Each entry's message becomes a template (see templates.py). Entries with
   the same template, service and level form one group.
3. For each group: how many times it happened, first and last time, and the
   first few entries as examples (they point back to file and line).
4. Spike: did it happen clearly more often during the incident than before?
   Rate during = count in [incident start, incident end] / window length.
   Rate before = count before the start / time covered by the logs before it.
   A spike needs at least 3 occurrences during the incident, and a rate at
   least 3x the rate before (or no occurrences before at all).
5. Ranking: spikes first, then the most frequent.
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from app.preprocessing.templates import message_template

GROUPED_LEVELS = frozenset({"WARN", "ERROR", "FATAL"})
# For entries without a level: words that mean something went wrong.
ERROR_WORDS = re.compile(
    r"\b(?:error|errors|fail(?:ed|ure|ing)?|exception|fatal|critical|panic|timed? ?out|timeout"
    r"|refused|denied|unreachable|unavailable|invalid|expired|exceed(?:s|ed)?|truncated"
    r"|no space|out of memory|cannot|can't|could not|unable|down|lost|reject(?:ed)?|abort(?:ed)?"
    r"|lag|stale|degraded|dropp?(?:ed|ing))\b",
    re.IGNORECASE,
)
SAMPLE_SIZE = 5
SPIKE_MIN_COUNT = 3
SPIKE_RATIO = 3.0
FINGERPRINT_LENGTH = 12


def fingerprint(template: str, service: str | None, level: str | None) -> str:
    """A short, stable name for a group: the same template, service and level
    always give the same 12 hex characters, however often groups are rebuilt.
    (Migration 0007 computes the same value in SQL: keep the two in step.)
    """
    key = "\x1f".join((template, service or "", level or ""))
    return hashlib.sha256(key.encode()).hexdigest()[:FINGERPRINT_LENGTH]


@dataclass(frozen=True)
class EntryInfo:
    """The few fields of a log entry that grouping needs."""

    id: int
    message: str
    level: str | None
    service: str | None
    timestamp: datetime | None


@dataclass(frozen=True)
class IncidentWindow:
    """When the incident happened. Without a start, nothing is marked as a spike."""

    start: datetime | None
    end: datetime | None  # None: still open, use the last log timestamp


@dataclass
class Group:
    template: str
    service: str | None
    level: str | None
    count: int = 0
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    sample_entry_ids: list[int] = field(default_factory=list)
    last_entry_id: int | None = None  # the entry at last_seen (when it stopped)
    count_before: int = 0  # occurrences before the incident started
    count_during: int = 0  # occurrences during the incident
    is_spike: bool = False

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.template, self.service, self.level)

    def add(self, entry: EntryInfo) -> None:
        self.count += 1
        if len(self.sample_entry_ids) < SAMPLE_SIZE:
            self.sample_entry_ids.append(entry.id)
        if entry.timestamp is not None:
            if self.first_seen is None or entry.timestamp < self.first_seen:
                self.first_seen = entry.timestamp
            if self.last_seen is None or entry.timestamp >= self.last_seen:
                self.last_seen = entry.timestamp
                self.last_entry_id = entry.id


def counts_as_error(entry: EntryInfo) -> bool:
    if entry.level is not None:
        return entry.level in GROUPED_LEVELS
    return ERROR_WORDS.search(entry.message) is not None


def group_entries(
    entries: Iterable[EntryInfo],
    window: IncidentWindow,
    logs_start: datetime | None = None,
    logs_end: datetime | None = None,
) -> list[Group]:
    """Group the error entries and rank them (spikes first, then by count).

    `logs_start`/`logs_end`: the time span of *all* the incident's log entries
    (not only errors), used to measure the "before" period fairly.
    """
    groups: dict[tuple[str, str | None, str | None], Group] = {}
    start, end = window.start, window.end or logs_end
    for entry in entries:
        if not counts_as_error(entry):
            continue
        template = message_template(entry.message)
        key = (template, entry.service, entry.level)
        group = groups.get(key)
        if group is None:
            group = groups[key] = Group(template, entry.service, entry.level)
        group.add(entry)
        if start is not None and entry.timestamp is not None:
            if entry.timestamp < start:
                group.count_before += 1
            elif end is None or entry.timestamp <= end:
                group.count_during += 1

    for group in groups.values():
        group.is_spike = _is_spike(group, start, end, logs_start)
    return sorted(groups.values(), key=lambda g: (not g.is_spike, -g.count, g.template))


def _is_spike(
    group: Group, start: datetime | None, end: datetime | None, logs_start: datetime | None
) -> bool:
    if start is None or end is None or group.count_during < SPIKE_MIN_COUNT:
        return False
    if logs_start is None or logs_start >= start:
        return True  # no logs from before the incident: nothing to compare with
    during_seconds = max((end - start).total_seconds(), 1.0)
    before_seconds = max((start - logs_start).total_seconds(), 1.0)
    rate_during = group.count_during / during_seconds
    # Never seen before? Count it as once: otherwise any rare background
    # error that happens to fall in the window would look like a spike.
    rate_before = max(group.count_before, 1) / before_seconds
    return rate_during >= SPIKE_RATIO * rate_before
