"""Per-user rate limit on the AI endpoints (IIAPP-8; OWASP LLM10, unbounded
consumption). AI_RATE_LIMIT_PER_MINUTE requests per user per minute, counted
in this process (one API process in our Compose setup). 0 turns it off.

Pure Python: no FastAPI, no database.
"""

import threading
from collections import defaultdict, deque
from time import monotonic

WINDOW_SECONDS = 60.0


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, now: float | None = None) -> float | None:
        """Count one request for `key`. Returns None if allowed, or the seconds
        to wait if `key` already made `limit` requests in the last minute."""
        now = monotonic() if now is None else now
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                return max(1.0, WINDOW_SECONDS - (now - hits[0]))
            hits.append(now)
            return None

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


ai_limiter = RateLimiter()
