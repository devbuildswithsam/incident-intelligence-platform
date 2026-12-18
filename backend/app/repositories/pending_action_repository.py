"""Database queries for pending actions. No commits."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.pending_action import PendingAction


class PendingActionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, action_id: int) -> PendingAction | None:
        return self.session.get(PendingAction, action_id)

    def get_for_update(self, action_id: int) -> PendingAction | None:
        """Lock the row until commit, so two requests can't execute it twice."""
        query = select(PendingAction).where(PendingAction.id == action_id).with_for_update()
        return self.session.scalars(query).first()

    def add(self, action: PendingAction) -> PendingAction:
        self.session.add(action)
        return action

    def list_for_incident(self, incident_id: int) -> list[PendingAction]:
        """Newest first."""
        query = (
            select(PendingAction)
            .where(PendingAction.incident_id == incident_id)
            .order_by(PendingAction.id.desc())
        )
        return list(self.session.scalars(query))
