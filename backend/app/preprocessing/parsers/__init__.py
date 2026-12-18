"""Log parsers: turn log lines of different formats into one normalised shape.

    parser = detect_parser(first_lines)        # jsonl, syslog, text or raw
    for entry in parser.parse(all_lines):      # ParsedEntry objects
        ...

To support a new format, subclass `LogParser`, implement `parse_line`, and
add an instance to `PARSERS` in detect.py.
"""

from app.preprocessing.parsers.base import LEVELS, LogParser, ParsedEntry
from app.preprocessing.parsers.detect import BY_NAME, detect_parser

__all__ = ["BY_NAME", "LEVELS", "LogParser", "ParsedEntry", "detect_parser"]
