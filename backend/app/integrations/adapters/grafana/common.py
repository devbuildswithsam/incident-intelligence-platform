"""What the mock and the real Grafana adapter share (OPS-79): the operations,
the time windows, and the compact shape of an answer.

Every read is about **one service** and a **window around a moment** (the
incident's start). Windows have upper limits, so a read can't pull months of
data. Answers are summaries (min, max, mean, first, last, when it peaked),
not raw points: they have to fit the investigation's evidence budget.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.integrations.adapters.base import IncidentFacts, Operation, Read
from app.integrations.http import IntegrationError

OPERATIONS = (
    Operation(
        "query_metrics",
        "The service's dashboard panels around a moment (summaries per series)",
    ),
    Operation(
        "annotations", "Annotations (deployments, changes) about the service before a moment"
    ),
    Operation("alerts", "Alert state changes for the service around a moment"),
)

LIMITS = {  # argument: (default, maximum)
    "minutes_before": (60, 24 * 60),
    "minutes_after": (30, 6 * 60),
    "hours_before": (24, 72),
    "hours_after": (2, 24),
}
MAX_PANELS = 8
MAX_SERIES = 5
MAX_ANNOTATIONS = 10
MAX_ALERTS = 15
TEXT_CHARS = 200


def slug(name: str) -> str:
    """ "Payment gateway" -> "payment-gateway"."""
    return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="minutes").replace("+00:00", "Z")


def from_ms(value: Any) -> datetime:
    return datetime.fromtimestamp(float(value) / 1000, UTC)


def to_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def service_name(arguments: dict[str, Any]) -> str:
    name = str(arguments.get("service") or "").strip()
    if not name:
        raise IntegrationError("Give a service (the incident's affected system).")
    return name[:200]


def window(
    arguments: dict[str, Any], before: str, after: str
) -> tuple[datetime, datetime, datetime]:
    """(around, start, end) from `around` and the before/after arguments,
    within their limits."""
    raw = arguments.get("around")
    try:
        around = datetime.fromisoformat(str(raw)) if raw else datetime.now(UTC)
    except ValueError as error:
        raise IntegrationError("around must be an ISO time, e.g. 2026-11-28T10:30:00Z") from error
    around = around if around.tzinfo else around.replace(tzinfo=UTC)
    spans = []
    for name in (before, after):
        default, maximum = LIMITS[name]
        try:
            value = int(arguments.get(name, default))
        except (TypeError, ValueError) as error:
            raise IntegrationError(f"{name} must be a number.") from error
        spans.append(max(0, min(value, maximum)))
    unit = "minutes" if before.startswith("minutes") else "hours"
    start = around - timedelta(**{unit: spans[0]})
    end = around + timedelta(**{unit: spans[1]})
    return around, start, end


def summarize(name: str, times: list[datetime], values: list[float | None]) -> dict[str, Any]:
    """A series in a few numbers."""
    points = [(t, v) for t, v in zip(times, values, strict=False) if v is not None]
    if not points:
        return {"series": name, "points": 0}
    numbers = [v for _, v in points]
    peak_time, peak = max(points, key=lambda point: point[1])
    return {
        "series": name,
        "points": len(points),
        "first": round(numbers[0], 2),
        "last": round(numbers[-1], 2),
        "min": round(min(numbers), 2),
        "max": round(peak, 2),
        "mean": round(sum(numbers) / len(numbers), 2),
        "max_at": iso(peak_time),
    }


def excerpt(text: str, limit: int = TEXT_CHARS) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def plan_investigation_reads(facts: IncidentFacts) -> list[Read]:
    """Metrics, annotations and alerts of the affected system around the start."""
    if not facts.affected_system or not facts.started_at:
        return []
    base = {"service": facts.affected_system, "around": iso(facts.started_at)}
    return [
        ("query_metrics", dict(base)),
        ("annotations", dict(base)),
        ("alerts", dict(base)),
    ]
