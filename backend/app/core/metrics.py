"""Request metrics kept in memory, and the Prometheus text format (OPS-91).

Prometheus scrapes a plain text page that lists numbers with labels:

    # HELP incident_intel_http_requests_total HTTP requests handled.
    # TYPE incident_intel_http_requests_total counter
    incident_intel_http_requests_total{method="GET",route="/api/incidents",status="200"} 42

Written by hand (a few dozen lines) instead of adding a client library. The
request counters live in this process's memory, so they start at zero after a
restart; Prometheus handles that ("counter resets"). Everything else on
/api/metrics (jobs, LLM calls, tool calls) is read from the database, where
it's already recorded.

No FastAPI imports: plain Python.
"""

import threading
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

# Request duration buckets, in seconds (upper bounds; +Inf is added).
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


@dataclass
class _Histogram:
    counts: list[int] = field(default_factory=lambda: [0] * len(BUCKETS))
    total: int = 0
    sum: float = 0.0


class RequestMetrics:
    """Counts and durations of HTTP requests, by method, route and status."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self.durations: dict[tuple[str, str], _Histogram] = defaultdict(_Histogram)

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        with self._lock:
            self.requests[(method, route, str(status))] += 1
            histogram = self.durations[(method, route)]
            histogram.total += 1
            histogram.sum += seconds
            for index, bound in enumerate(BUCKETS):
                if seconds <= bound:
                    histogram.counts[index] += 1

    def reset(self) -> None:
        with self._lock:
            self.requests.clear()
            self.durations.clear()

    def lines(self) -> list[str]:
        with self._lock:
            out = header("incident_intel_http_requests_total", "counter", "HTTP requests handled.")
            for (method, route, status), count in sorted(self.requests.items()):
                labels = (("method", method), ("route", route), ("status", status))
                out.append(sample("incident_intel_http_requests_total", labels, count))
            name = "incident_intel_http_request_duration_seconds"
            out += header(name, "histogram", "Time to answer an HTTP request.")
            for (method, route), histogram in sorted(self.durations.items()):
                base = (("method", method), ("route", route))
                # Bucket counts are cumulative: requests that took <= the bound.
                for bound, count in zip(BUCKETS, histogram.counts, strict=True):
                    out.append(sample(f"{name}_bucket", (*base, ("le", str(bound))), count))
                out.append(sample(f"{name}_bucket", (*base, ("le", "+Inf")), histogram.total))
                out.append(sample(f"{name}_sum", base, round(histogram.sum, 6)))
                out.append(sample(f"{name}_count", base, histogram.total))
            return out


REQUESTS = RequestMetrics()


def escape(value: str) -> str:
    """A label value as Prometheus expects it: backslash, quote and newline escaped."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def sample(name: str, labels: Sequence[tuple[str, str]], value: float) -> str:
    if labels:
        inside = ",".join(f'{key}="{escape(str(val))}"' for key, val in labels)
        return f"{name}{{{inside}}} {value}"
    return f"{name} {value}"


def header(name: str, kind: str, help_text: str) -> list[str]:
    return [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}"]


def render(blocks: Iterable[list[str]]) -> str:
    """The whole page: blocks of lines, one metric family each, ending with a newline."""
    return "\n".join(line for block in blocks for line in block) + "\n"
