"""What every log parser shares: the entry shape, the parsing loop and helpers.

A parser reads a log file line by line and produces `ParsedEntry` objects:
one per log event. A Java stack trace spreads one event over many lines; those
"continuation" lines are attached to the entry before them, so the entry
covers lines `line_no` to `end_line_no` of the file. Every entry can be traced
back to exactly where it came from.

Log files are untrusted data. Parsers only read them; nothing in a log line is
ever treated as an instruction.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

# Lines that belong to the event above them rather than starting a new one:
#   "\tat com.example.Foo.bar(Foo.java:12)"   (indented)
#   "Caused by: java.io.IOException: ..."
#   "Traceback (most recent call last):"    (Python)
#   "java.io.IOException: No space left on device"   (an exception's name)
_EXCEPTION_LINE = re.compile(
    r"^(?:[a-zA-Z_$][\w$]*\.)*[A-Z][\w$]*(?:Exception|Error|Throwable|Fault)\b"
)
_CONTINUATION_PREFIXES = ("Caused by:", "Traceback (most recent call last)", "Suppressed:")

LEVELS = ("DEBUG", "INFO", "WARN", "ERROR", "FATAL")
_LEVEL_ALIASES = {
    "TRACE": "DEBUG",
    "FINE": "DEBUG",
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "NOTICE": "INFO",
    "LOG": "INFO",  # PostgreSQL's ordinary messages
    "WARN": "WARN",
    "WARNING": "WARN",
    "ERR": "ERROR",
    "ERROR": "ERROR",
    "SEVERE": "ERROR",
    "CRITICAL": "FATAL",
    "CRIT": "FATAL",
    "ALERT": "FATAL",
    "EMERG": "FATAL",
    "PANIC": "FATAL",
    "FATAL": "FATAL",
}


@dataclass
class ParsedEntry:
    """One log event, in the same shape whatever the file's format was."""

    line_no: int  # first line of the event in the file (1 = first line)
    raw: str  # the original text, exactly as in the file (kept locally only)
    message: str = ""
    end_line_no: int = 0  # last line (same as line_no unless a stack trace follows)
    timestamp: datetime | None = None
    level: str | None = None  # one of LEVELS, or None if the line doesn't say
    service: str | None = None
    host: str | None = None
    logger: str | None = None
    trace_id: str | None = None
    request_id: str | None = None
    transaction_id: str | None = None
    stack_trace: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.end_line_no:
            self.end_line_no = self.line_no

    def add_continuation(self, line_no: int, line: str) -> None:
        """Attach a stack-trace (or other follow-on) line to this entry."""
        self.raw = f"{self.raw}\n{line}"
        self.stack_trace = f"{self.stack_trace}\n{line}" if self.stack_trace else line
        self.end_line_no = line_no


def is_continuation(line: str) -> bool:
    """Does this line look like it continues the event above it?"""
    return (
        line[:1] in (" ", "\t")
        or line.startswith(_CONTINUATION_PREFIXES)
        or _EXCEPTION_LINE.match(line) is not None
    )


def normalise_level(value: object) -> str | None:
    """'warning' -> 'WARN', 'CRITICAL' -> 'FATAL', unknown -> None."""
    if not isinstance(value, str):
        return None
    return _LEVEL_ALIASES.get(value.strip().upper())


def parse_timestamp(value: object) -> datetime | None:
    """Read an ISO-8601-like timestamp. Without a time zone, UTC is assumed.

    Accepts "2026-10-02 03:20:41,157" (comma before the milliseconds, as
    Java's logback writes it), "...T...Z" and "+00:00" offsets. Anything else
    gives None rather than an error: a strange timestamp shouldn't lose the line.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace(",", ".")
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # Python reads at most 6 digits of fractions; trim nanoseconds.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class LogParser:
    """Base class. A parser for one format implements `parse_line`.

    `parse_line` returns an entry for a line that starts a new event, or None
    for a line it doesn't recognise. Unrecognised lines are attached to the
    previous entry (stack traces); if there is none yet, they become an entry
    of their own, so no line is ever lost.
    """

    name = "base"
    # True: unrecognised lines are stack-trace lines of the entry above
    # (text and syslog). False: every line is its own event (JSON lines).
    continuation_lines = True

    def parse_line(self, line_no: int, line: str) -> ParsedEntry | None:
        raise NotImplementedError

    def detect(self, sample: list[str]) -> float:
        """How well does this format fit? 0.0 (not at all) to 1.0 (every line).

        Blank lines and stack-trace lines are ignored: only lines that should
        start an event count.
        """
        candidates = [line for line in sample if line.strip() and not is_continuation(line)]
        if not candidates:
            return 0.0
        matches = sum(1 for n, line in enumerate(candidates, 1) if self.parse_line(n, line))
        return matches / len(candidates)

    def parse(self, lines: Iterable[str]) -> Iterator[ParsedEntry]:
        """Parse a whole file (an iterable of lines, with or without '\\n')."""
        current: ParsedEntry | None = None
        for line_no, line in enumerate(lines, 1):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue  # blank lines carry no event
            entry = self.parse_line(line_no, line)
            if entry is None and self.continuation_lines and current is not None:
                current.add_continuation(line_no, line)
                continue
            if current is not None:
                yield current
            current = entry or ParsedEntry(line_no=line_no, raw=line, message=line.strip())
        if current is not None:
            yield current


_KEY_VALUE = re.compile(r"(?<![\w.-])([a-zA-Z_][\w.-]*)=(\"[^\"]*\"|\S+)")
_TRACE_KEYS = ("trace", "trace_id", "traceid", "trace-id")
_REQUEST_KEYS = ("req", "request_id", "requestid", "request-id", "req_id")
_TRANSACTION_KEYS = ("txn", "txn_id", "transaction_id", "transactionid", "tx_id")


def key_values(text: str) -> dict[str, str]:
    """`a=1 b="x y"` -> {"a": "1", "b": "x y"}."""
    return {key: value.strip('"') for key, value in _KEY_VALUE.findall(text)}


def take_ids(entry: ParsedEntry, values: dict[str, Any]) -> None:
    """Fill the entry's trace/request/transaction IDs from a dict of values."""
    lowered = {str(key).lower(): value for key, value in values.items()}
    for attribute, keys in (
        ("trace_id", _TRACE_KEYS),
        ("request_id", _REQUEST_KEYS),
        ("transaction_id", _TRANSACTION_KEYS),
    ):
        if getattr(entry, attribute):
            continue
        for key in keys:
            value = lowered.get(key)
            if value not in (None, ""):
                setattr(entry, attribute, str(value))
                break
