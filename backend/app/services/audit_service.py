"""AuditService: records who changed what, when, and the values before/after.

How to use it (from another service, never from a route):

    audit = AuditService(session)
    session.add(incident)
    session.flush()                     # incident.id is known now
    audit.record_created("incident", incident.id, snapshot(incident))
    session.commit()                    # incident + audit event, together

The service only *adds* the event to the caller's session; it never commits.
The caller's single commit saves the change and its audit event in one
database transaction, so either both are saved or neither is. There's no
"changed but not audited" state.
"""

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.core.request_context import current_actor
from app.db.base import Base
from app.models.audit_event import AuditEvent
from app.repositories.audit_repository import AuditRepository

# Bookkeeping columns that change on every update; they'd only add noise.
DEFAULT_IGNORED_FIELDS = frozenset({"created_at", "updated_at"})


def to_jsonable(value: Any) -> Any:
    """Convert a value into something JSON can store (dates -> ISO text, enums -> value)."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal | UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [to_jsonable(item) for item in value]
    raise TypeError(f"Cannot store {type(value).__name__} in the audit log")


def snapshot(obj: Base, exclude: Iterable[str] = DEFAULT_IGNORED_FIELDS) -> dict[str, Any]:
    """All column values of a model object, as a JSON-ready dict."""
    excluded = set(exclude)
    return {
        column.key: to_jsonable(getattr(obj, column.key))
        for column in inspect(obj).mapper.column_attrs
        if column.key not in excluded
    }


def changed_fields(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    ignore: Iterable[str] = DEFAULT_IGNORED_FIELDS,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Only the fields whose value differs, as (old values, new values).

    changed_fields({"status": "New", "title": "A"}, {"status": "Resolved", "title": "A"})
    -> ({"status": "New"}, {"status": "Resolved"})
    """
    ignored = set(ignore)
    old, new = to_jsonable(before), to_jsonable(after)
    keys = (old.keys() | new.keys()) - ignored
    changed = sorted(key for key in keys if old.get(key) != new.get(key))
    return {key: old.get(key) for key in changed}, {key: new.get(key) for key in changed}


class AuditService:
    def __init__(self, session: Session, actor: str | None = None) -> None:
        self.repository = AuditRepository(session)
        self.actor = actor or current_actor()

    def record(
        self,
        *,
        action: str,
        entity_type: str,
        entity_id: int | str,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        note: str | None = None,
    ) -> AuditEvent:
        """Add one audit event to the session (saved by the caller's commit)."""
        event = AuditEvent(
            actor=self.actor,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=to_jsonable(before) if before is not None else None,
            after=to_jsonable(after) if after is not None else None,
            note=note,
        )
        return self.repository.add(event)

    def record_created(
        self,
        entity_type: str,
        entity_id: int | str,
        values: Mapping[str, Any],
        note: str | None = None,
    ) -> AuditEvent:
        """A new record: store all its values as `after`."""
        return self.record(
            action=f"{entity_type}.created",
            entity_type=entity_type,
            entity_id=entity_id,
            after=values,
            note=note,
        )

    def record_changes(
        self,
        entity_type: str,
        entity_id: int | str,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
        *,
        action: str | None = None,
        note: str | None = None,
    ) -> AuditEvent | None:
        """A changed record: store only the fields that changed.

        Returns None (and records nothing) if nothing actually changed.
        """
        old, new = changed_fields(before, after)
        if not new and not old:
            return None
        return self.record(
            action=action or f"{entity_type}.updated",
            entity_type=entity_type,
            entity_id=entity_id,
            before=old,
            after=new,
            note=note,
        )

    def history(self, entity_type: str, entity_id: int | str) -> list[AuditEvent]:
        """All audit events of one record, oldest first."""
        return self.repository.list_for_entity(entity_type, str(entity_id))
