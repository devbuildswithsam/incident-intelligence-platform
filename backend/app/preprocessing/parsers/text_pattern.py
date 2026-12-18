"""Plain-text logs that start each event with a timestamp and a level.

The common layout of Java (logback/log4j) and many Python apps:

    2026-10-02 03:20:41,157 ERROR [worker-11] c.a.Exporter [trace=42a0 req=b95f] - Export failed
    java.io.IOException: No space left on device
        at java.base/java.io.FileOutputStream.writeBytes(Native Method)

Only the timestamp and level are required; the [thread], logger, [context]
and "- " parts are optional. Lines that don't start this way (the stack
trace above) are attached to the event before them.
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
    r"^(?P<ts>\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[.,]\d{1,9})?(?:Z|[+-]\d\d:?\d\d)?)\s+"
    r"(?P<level>TRACE|DEBUG|INFO|NOTICE|WARN(?:ING)?|ERROR|SEVERE|CRITICAL|FATAL)\s+"
    r"(?:\[(?P<thread>[^\]]*)\]\s+)?"
    r"(?:(?P<logger>[\w.$]+)\s+(?=\[|-\s))?"
    r"(?:\[(?P<context>[^\]]*)\]\s+)?"
    r"(?:-\s+)?"
    r"(?P<message>.*)$"
)


class TextPatternParser(LogParser):
    name = "text"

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
            level=normalise_level(match["level"]),
            logger=match["logger"],
        )
        if match["thread"]:
            entry.attributes["thread"] = match["thread"]
        # IDs can be in the [context] block or in the message's key=value pairs.
        context = key_values(match["context"] or "")
        fields = key_values(message)
        take_ids(entry, context)
        take_ids(entry, fields)
        if fields:
            entry.attributes["fields"] = fields
        return entry
