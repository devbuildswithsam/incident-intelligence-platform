"""Database queries for LLM calls. No business rules, no commits."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.llm_call import LlmCall


class LlmCallRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, call: LlmCall) -> LlmCall:
        self.session.add(call)
        return call

    def list_recent(self, limit: int = 50, investigation_id: int | None = None) -> list[LlmCall]:
        """Newest first, optionally only one investigation's calls."""
        query = select(LlmCall).order_by(LlmCall.created_at.desc(), LlmCall.id.desc()).limit(limit)
        if investigation_id is not None:
            query = query.where(LlmCall.investigation_id == investigation_id)
        return list(self.session.scalars(query))
