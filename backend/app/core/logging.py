"""Log output for the API and the worker (OPS-91).

Two formats, chosen with LOG_FORMAT:

- text (default), easy to read in a terminal:
      2026-12-07 10:42:03,120 INFO [3f9c2a1b] app.requests: GET /api/incidents 200 12ms
- json, one object per line, for log collectors (Loki, Elasticsearch, ...):
      {"time": "...", "level": "INFO", "logger": "app.requests",
       "request_id": "3f9c2a1b", "message": "GET /api/incidents 200 12ms"}

Every line carries the request ID (see app.core.request_context), so all the
lines of one request, and of the jobs it queued, can be found together. Lines
outside a request show "-".

No FastAPI imports: the worker uses this module too.
"""

import json
import logging
from datetime import UTC, datetime

from app.core.request_context import current_request_id

TEXT_FORMAT = "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"
_MARK = "_incident_intel_handler"  # our handler, so configuring twice doesn't add a second one


class RequestIdFilter(logging.Filter):
    """Adds `record.request_id` (or "-") to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = current_request_id() or "-"
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Extra fields passed with `extra=` are included."""

    STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "request_id"}

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", None) or current_request_id(),
            "message": record.getMessage(),
        }
        data |= {k: v for k, v in vars(record).items() if k not in self.STANDARD}
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str, ensure_ascii=False)


def configure_logging(log_format: str = "text", level: str = "INFO") -> None:
    """Send the app's log lines to stderr in the chosen format (idempotent)."""
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _MARK, False)]:
        root.removeHandler(handler)
    handler = logging.StreamHandler()
    setattr(handler, _MARK, True)
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(
        JsonFormatter() if log_format == "json" else logging.Formatter(TEXT_FORMAT)
    )
    root.addHandler(handler)
    root.setLevel(level)
