"""The fallback for formats we don't recognise: one entry per line.

It still picks up a timestamp at the start of the line and a level word
(ERROR, WARN, ...) if it finds them, so even unknown logs can be sorted by
time and filtered by level. Nothing is attached to anything: without knowing
the format, we can't tell a stack trace from a new event.
"""

import re

from app.preprocessing.parsers.base import LogParser, ParsedEntry, normalise_level, parse_timestamp

LEADING_TIMESTAMP = re.compile(
    r"^\[?(?P<ts>\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[.,]\d{1,9})?(?:Z|[+-]\d\d:?\d\d)?)\]?"
)
LEVEL_WORD = re.compile(
    r"\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|SEVERE|CRITICAL|FATAL)\b", re.IGNORECASE
)


class RawParser(LogParser):
    name = "raw"
    continuation_lines = False

    def parse_line(self, line_no: int, line: str) -> ParsedEntry:
        entry = ParsedEntry(line_no=line_no, raw=line, message=line.strip())
        timestamp = LEADING_TIMESTAMP.match(line)
        if timestamp:
            entry.timestamp = parse_timestamp(timestamp["ts"])
        level = LEVEL_WORD.search(line[:120])  # only near the start, not deep in a message
        if level:
            entry.level = normalise_level(level[1])
        return entry

    def detect(self, sample: list[str]) -> float:
        return 0.0  # never "detected": it's what we use when nothing else fits
