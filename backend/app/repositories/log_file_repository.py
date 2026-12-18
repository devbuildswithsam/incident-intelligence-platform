"""Database queries for log files. No business rules, no commits."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.log_file import LogFile


class LogFileRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, log_file_id: int) -> LogFile | None:
        return self.session.get(LogFile, log_file_id)

    def add(self, log_file: LogFile) -> LogFile:
        self.session.add(log_file)
        return log_file

    def list_for_incident(self, incident_id: int) -> list[LogFile]:
        query = (
            select(LogFile)
            .where(LogFile.incident_id == incident_id)
            .order_by(LogFile.uploaded_at, LogFile.id)
        )
        return list(self.session.scalars(query))

    def find_by_hash(self, incident_id: int, sha256: str) -> LogFile | None:
        query = select(LogFile).where(LogFile.incident_id == incident_id, LogFile.sha256 == sha256)
        return self.session.scalars(query).first()
