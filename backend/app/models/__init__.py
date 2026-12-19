"""Database tables (SQLAlchemy models).

Import every model here, so `import app.models` registers all tables on
`Base.metadata` (Alembic's env.py relies on this).
"""

from app.models.audit_event import AuditEvent
from app.models.document import (
    Document,
    DocumentCategory,
    DocumentPage,
    DocumentStatus,
    DocumentType,
)
from app.models.error_group import ErrorGroup
from app.models.feedback import Rating, ReportFeedback, ValidatedResolution
from app.models.incident import (
    Incident,
    IncidentCategory,
    IncidentEnvironment,
    IncidentPriority,
    IncidentStatus,
)
from app.models.investigation import Investigation, RcaReportRecord
from app.models.job import Job, JobStatus, JobStep, StepStatus
from app.models.knowledge import (
    EmbeddingConfig,
    EmbeddingConfigStatus,
    KnowledgeChunk,
    KnowledgeSourceType,
)
from app.models.llm_call import LlmCall, LlmCallStatus
from app.models.log_entry import LogEntry, LogLevel
from app.models.log_file import LogFile, LogFileStatus
from app.models.mcp_tool_call import McpCallStatus, McpToolCall
from app.models.pending_action import ActionStatus, ActionType, PendingAction
from app.models.root_cause import RootCause, RootCauseSource, RootCauseStatus
from app.models.timeline_marker import MarkerKind, TimelineMarker
from app.models.user import ApiToken, RefreshToken, Role, User

__all__ = [
    "ActionStatus",
    "ActionType",
    "AuditEvent",
    "Document",
    "DocumentCategory",
    "DocumentPage",
    "DocumentStatus",
    "DocumentType",
    "EmbeddingConfig",
    "EmbeddingConfigStatus",
    "ErrorGroup",
    "Incident",
    "IncidentCategory",
    "IncidentEnvironment",
    "IncidentPriority",
    "IncidentStatus",
    "Investigation",
    "Job",
    "JobStatus",
    "JobStep",
    "KnowledgeChunk",
    "KnowledgeSourceType",
    "LlmCall",
    "LlmCallStatus",
    "LogEntry",
    "LogFile",
    "LogFileStatus",
    "LogLevel",
    "MarkerKind",
    "McpCallStatus",
    "McpToolCall",
    "PendingAction",
    "Rating",
    "RcaReportRecord",
    "ReportFeedback",
    "RefreshToken",
    "Role",
    "RootCause",
    "RootCauseSource",
    "RootCauseStatus",
    "StepStatus",
    "TimelineMarker",
    "User",
    "ApiToken",
    "ValidatedResolution",
]
