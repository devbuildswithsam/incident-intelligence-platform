"""More targeted evidence for a weak report's second pass (OPS-63).

Two sources, both from this incident's own logs:

1. **IDs the model cited but wasn't shown** (`EV-LOG-12:47` that exists
   but wasn't in the pack, or an error group's ID): the real line is added,
   so the model can check whether it really says what it claimed.
2. **Lines with the unsupported claims' distinctive words** (from
   `app/ai/second_pass.claim_keywords`): warnings and errors first, info
   lines only when a word finds no warning or error.

Every line is redacted with the same redactor as the evidence summary, which
is built again here. Without that, <EMAIL_1> in the extra lines could
mean someone else than <EMAIL_1> in the summary. Lines already in the pack
are not repeated. The block is capped (MAX_LINES, MAX_CHARS), so the second
call costs at most a little more than the first.
"""

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.evidence.ids import GroupEvidence, InvalidEvidenceId, LogEvidence, parse_evidence_id
from app.models.log_entry import LogEntry, LogLevel
from app.preprocessing.redaction import Redactor, drop_partial_placeholder
from app.repositories.error_group_repository import ErrorGroupRepository
from app.repositories.log_entry_repository import LogEntryRepository
from app.repositories.log_file_repository import LogFileRepository
from app.services.evidence_service import EvidenceService

MAX_LINES = 12
MAX_CHARS = 3000
MAX_MESSAGE = 300
LINES_PER_KEYWORD = 3
SEVERE = (LogLevel.WARN, LogLevel.ERROR, LogLevel.FATAL)
HEADER = "ADDITIONAL EVIDENCE (second pass): more log lines from this incident"


@dataclass
class ExtraEvidence:
    summary: str  # the redacted evidence summary, built again with the same redactor
    block: str  # the extra lines (redacted), "" if none were found
    evidence_ids: list[str] = field(default_factory=list)  # the extra lines' IDs
    summary_ids: list[str] = field(default_factory=list)  # the summary's own evidence IDs
    from_cited_ids: int = 0  # lines behind IDs the model cited but wasn't shown
    keywords: list[str] = field(default_factory=list)

    @property
    def evidence(self) -> str:
        """What the model sees in <evidence> on the second call."""
        return self.summary + ("\n\n" + self.block if self.block else "")


def _cut(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return drop_partial_placeholder(text[: limit - 1]).rstrip() + "…"


class SecondPassService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.entries = LogEntryRepository(session)
        self.files = LogFileRepository(session)
        self.groups = ErrorGroupRepository(session)

    def extra_evidence(
        self,
        incident_id: int,
        summary_max_chars: int,
        pack_ids: list[str],
        cited_not_shown: list[str],
        keywords: list[str],
    ) -> ExtraEvidence:
        redactor = Redactor.from_settings()
        summary = EvidenceService(self.session, summary_max_chars).summary(incident_id, redactor)
        seen = set(pack_ids)
        picked: list[LogEntry] = []

        def take(entry: LogEntry) -> None:
            if entry.evidence_id not in seen and len(picked) < MAX_LINES:
                seen.add(entry.evidence_id)
                picked.append(entry)

        for evidence_id in cited_not_shown:
            entry = self._cited_entry(incident_id, evidence_id)
            if entry is not None:
                take(entry)
        from_cited = len(picked)
        for keyword in keywords:
            found = self.entries.keyword_matches(incident_id, keyword, SEVERE, LINES_PER_KEYWORD)
            if not found:
                found = self.entries.keyword_matches(
                    incident_id, keyword, (LogLevel.INFO,), LINES_PER_KEYWORD - 1
                )
            for entry in found:
                take(entry)

        lines, ids, size = [], [], len(HEADER)
        for entry in picked:
            line = self._line(entry, redactor)
            if size + len(line) + 1 > MAX_CHARS:
                break
            lines.append(line)
            ids.append(entry.evidence_id)
            size += len(line) + 1
        block = "\n".join([HEADER, *lines]) if lines else ""
        return ExtraEvidence(
            summary=summary.text,
            summary_ids=summary.evidence_ids,
            block=block,
            evidence_ids=ids,
            from_cited_ids=min(from_cited, len(ids)),
            keywords=keywords,
        )

    def _cited_entry(self, incident_id: int, evidence_id: str) -> LogEntry | None:
        """The log line behind a cited ID, if it is one of this incident's."""
        try:
            ref = parse_evidence_id(evidence_id)
        except InvalidEvidenceId:
            return None
        if isinstance(ref, LogEvidence):
            log_file = self.files.get(ref.log_file_id)
            if log_file is None or log_file.incident_id != incident_id:
                return None
            return self.entries.find_at_line(ref.log_file_id, ref.line_no)
        if isinstance(ref, GroupEvidence) and ref.incident_id == incident_id:
            group = self.groups.get_by_fingerprint(ref.incident_id, ref.fingerprint)
            if group is None or not group.sample_entry_ids:
                return None
            return self.entries.get_many(group.sample_entry_ids[:1]).get(group.sample_entry_ids[0])
        return None

    @staticmethod
    def _line(entry: LogEntry, redactor: Redactor) -> str:
        """One redacted line: redact first, then shorten (never cut a secret in half)."""
        time = entry.timestamp.strftime("%Y-%m-%d %H:%M:%S") if entry.timestamp else "unknown"
        where = " ".join(
            part for part in (entry.level.value if entry.level else None, entry.service) if part
        )
        message = _cut(redactor.redact(entry.message or "").text, MAX_MESSAGE)
        exception = ""
        if entry.stack_trace:
            first = entry.stack_trace.split("\n", 1)[0]
            exception = " | exception: " + _cut(redactor.redact(first).text, 200)
        return f"- [{entry.evidence_id}] {time} {where}: {message}{exception}".replace("  ", " ")
