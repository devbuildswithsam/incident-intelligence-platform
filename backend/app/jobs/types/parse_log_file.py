"""Job type "parse_log_file": parse an uploaded log file into entries.

Payload: {"log_file_id": 12, "upload_dir": "/data/uploads"}: the file, and
the folder the API stored it in (the API and the worker share it; in Docker
it's the same volume). Created by the upload (OPS-18), which answers
as soon as the file is stored. A file that can't be parsed is not a failed
job: the job did its work, and the outcome ("failed", with the reason) is on
the log file itself.
"""

from pathlib import Path

from app.core.config import get_settings
from app.jobs.registry import JobContext, JobStepDef, JobType, register
from app.models.log_file import LogFileStatus
from app.repositories.log_file_repository import LogFileRepository

NAME = "parse_log_file"


def parse(context: JobContext) -> str:
    # Imported here: services import the job system, so a top-level import
    # would be circular.
    from app.services.log_file_service import LogFileService
    from app.services.log_parsing_service import LogParsingService

    log_file_id = int(context.payload["log_file_id"])
    log_file = LogFileRepository(context.session).get(log_file_id)
    if log_file is None:
        raise LookupError(f"Log file {log_file_id} no longer exists.")
    upload_dir = Path(context.payload.get("upload_dir") or get_settings().upload_dir)
    path = LogFileService(context.session, upload_dir, max_bytes=0).path_of(log_file)
    parsed = LogParsingService(context.session).parse(log_file, path)
    context.state["status"] = parsed.status.value
    if parsed.status == LogFileStatus.PARSED:
        return f"Parsed {parsed.entry_count or 0:,} entries ({parsed.format} format)."
    return "The file could not be parsed; see the log file for the reason."


register(JobType(NAME, (JobStepDef("parse", parse),)))
