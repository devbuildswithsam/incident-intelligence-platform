"""Who is acting right now: the signed-in user, a background job's requester, or nobody.

The audit log needs a name for every change. Services are plain Python and
don't know about HTTP requests, so the name travels in a *context variable*:
a value Python keeps separately for each request (each asyncio task, and each
thread it hands work to).

- The API's auth check sets it for the request (OPS-85).
- The job runner sets it to whoever queued the job, while the job runs.
- `current_actor()` gives it to services; with nobody set, the configured
  `AUDIT_DEFAULT_ACTOR` is used (auth off, scripts, tests).

No FastAPI imports here: the worker and scripts use this module too.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.core.config import get_settings

_actor: ContextVar[str | None] = ContextVar("incident_intel_actor", default=None)


def current_actor() -> str:
    """The name to record as the actor of a change."""
    return _actor.get() or get_settings().audit_default_actor


def signed_in_actor() -> str | None:
    """The actor set for this request or job, or None (nobody signed in)."""
    return _actor.get()


def set_actor(name: str | None) -> None:
    """Set the actor for the rest of this request (the auth check calls it)."""
    _actor.set(name)


@contextmanager
def acting_as(name: str | None) -> Iterator[None]:
    """Use `name` as the actor inside the `with` block, then restore the old one."""
    token = _actor.set(name)
    try:
        yield
    finally:
        _actor.reset(token)


# --- The request ID (OPS-91) ---------------------------------------------------------
#
# One ID per API request, so every log line, error and job it causes can be
# found together. The API middleware sets it (keeping a valid X-Request-ID the
# caller sent); the job runner sets the ID of the request that queued the job.

_request_id: ContextVar[str | None] = ContextVar("incident_intel_request_id", default=None)


def current_request_id() -> str | None:
    """The ID of the request (or job) being handled, or None (scripts, startup)."""
    return _request_id.get()


@contextmanager
def using_request_id(request_id: str | None) -> Iterator[None]:
    """Use `request_id` inside the `with` block, then restore the old one."""
    token = _request_id.set(request_id)
    try:
        yield
    finally:
        _request_id.reset(token)
