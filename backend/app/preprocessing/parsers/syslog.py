"""Syslog lines, as written by rsyslog/journald with ISO timestamps (RFC 5424 style):

    2026-10-02T02:32:00.232000+00:00 rpt-db-02 logrotate[30042]: error: skipping ...
    2026-10-02T02:28:22.131606+00:00 rpt-db-02 postgres[22551]: [8-1] LOG:  duration: 19.830 ms

Each line names the host and the program (with its process id). Syslog
doesn't write a level into the line itself, so we read it from the start of
the message when the program puts one there ("ERROR:", "[WARN]", "LOG:").
"""

import re

from app.preprocessing.parsers.base import (
    LogParser,
    ParsedEntry,
    key_values,
    normalise_level,
    parse_timestamp,
    take_ids,
)

LINE = re.compile(
    r"^(?P<ts>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))\s+"
    r"(?P<host>\S+)\s+"
    r"(?P<program>[\w./-]+)(?:\[(?P<pid>\d+)\])?:\s?"
    r"(?P<message>.*)$"
)
# "[8-1] ERROR:  ...", "ERROR: ...", "[ERROR] ...", "error: ..." (PostgreSQL adds "[8-1]").
LEVEL_PREFIX = re.compile(
    r"^(?:\[\d+-\d+\]\s+)?(?:\[(?P<bracketed>[A-Za-z]+)\]|(?P<word>[A-Za-z]+):)"
)


class SyslogParser(LogParser):
    name = "syslog"

    def parse_line(self, line_no: int, line: str) -> ParsedEntry | None:
        match = LINE.match(line)
        if match is None:
            return None
        message = match["message"].strip()
        entry = ParsedEntry(
            line_no=line_no,
            raw=line,
            message=message,
            timestamp=parse_timestamp(match["ts"]),
            host=match["host"],
            service=match["program"],
        )
        if match["pid"]:
            entry.attributes["pid"] = int(match["pid"])
        prefix = LEVEL_PREFIX.match(message)
        if prefix:
            entry.level = normalise_level(prefix["bracketed"] or prefix["word"])
        fields = key_values(message)
        take_ids(entry, fields)
        if fields:
            entry.attributes["fields"] = fields
        return entry
