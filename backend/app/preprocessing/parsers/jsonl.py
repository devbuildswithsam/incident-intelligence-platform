"""JSON lines: one JSON object per line, as most modern apps log.

    {"timestamp": "2026-10-06T10:18:28.913Z", "level": "INFO", "message": "..."}

Different libraries use different key names for the same thing ("msg" or
"message", "ts" or "@timestamp"), so each field has a list of accepted keys.
Keys we don't know are kept in `attributes`. A line that isn't a JSON object
still becomes an entry (just its raw text), so nothing is lost.
"""

import json
from typing import Any

from app.preprocessing.parsers.base import (
    LogParser,
    ParsedEntry,
    normalise_level,
    parse_timestamp,
)

# Our field -> the keys that can hold it, most common first.
FIELD_KEYS: dict[str, tuple[str, ...]] = {
    "timestamp": ("timestamp", "@timestamp", "ts", "time", "datetime", "date"),
    "level": ("level", "severity", "loglevel", "log_level", "levelname"),
    "message": ("message", "msg", "text", "event"),
    "service": ("service", "service_name", "app", "application"),
    "host": ("host", "hostname", "server", "node"),
    "logger": ("logger", "logger_name", "name"),
    "trace_id": ("trace_id", "traceId", "trace", "traceid"),
    "request_id": ("request_id", "requestId", "req_id", "req"),
    "transaction_id": ("transaction_id", "transactionId", "txn_id", "txn"),
    "stack_trace": ("stack_trace", "stacktrace", "stack", "exc_info", "exception"),
}


def _pop_first(values: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in values:
            return values.pop(key)
    return None


def _text(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, str) else json.dumps(value)


class JsonLinesParser(LogParser):
    name = "jsonl"
    continuation_lines = False  # every line is a complete event

    def parse_line(self, line_no: int, line: str) -> ParsedEntry | None:
        stripped = line.strip()
        if not stripped.startswith("{"):
            return None
        try:
            values = json.loads(stripped)
        except ValueError:
            return None
        if not isinstance(values, dict):
            return None

        found = {field: _pop_first(values, keys) for field, keys in FIELD_KEYS.items()}
        entry = ParsedEntry(
            line_no=line_no,
            raw=line,
            message=_text(found["message"]) or "",
            timestamp=parse_timestamp(found["timestamp"]),
            level=normalise_level(found["level"]),
            service=_text(found["service"]),
            host=_text(found["host"]),
            logger=_text(found["logger"]),
            trace_id=_text(found["trace_id"]),
            request_id=_text(found["request_id"]),
            transaction_id=_text(found["transaction_id"]),
            stack_trace=_text(found["stack_trace"]),
            attributes=values,  # everything else: thread, client_ip, duration_ms, ...
        )
        if found["level"] is not None and entry.level is None:
            entry.attributes["level"] = found["level"]  # unknown level: keep it
        return entry

    def detect(self, sample: list[str]) -> float:
        # JSON lines are never "continuation" lines, so count every non-blank line.
        lines = [line for line in sample if line.strip()]
        if not lines:
            return 0.0
        return sum(1 for n, line in enumerate(lines, 1) if self.parse_line(n, line)) / len(lines)
