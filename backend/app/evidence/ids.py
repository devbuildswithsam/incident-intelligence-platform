"""Evidence IDs: short, stable names for one piece of evidence.

    EV-LOG-12:47           log file 12, the log entry starting at line 47
    EV-GRP-7-3f2a9c01b4de  incident 7's error group with that fingerprint
    EV-MRK-5               timeline marker 5, added by an engineer
    EV-DOC-3#c2            knowledge base document 3, chunk 2 (counted from 0)
    EV-INC-10011           incident INC-10011, as a similar past incident (OPS-41)
    EV-TOOL-12             external MCP tool call 12 and its (redacted) answer (OPS-71)

Later stories add EV-MET-... The IDs are plain text,
so they survive being written into a prompt and copied back by an LLM, and
`find_evidence_ids` can pick them out of any answer to check them.
"""

import re
from dataclasses import dataclass

from app.preprocessing.grouping import FINGERPRINT_LENGTH


class InvalidEvidenceId(ValueError):
    """The text isn't an evidence ID we know how to read."""


@dataclass(frozen=True)
class LogEvidence:
    log_file_id: int
    line_no: int

    def __str__(self) -> str:
        return f"EV-LOG-{self.log_file_id}:{self.line_no}"


@dataclass(frozen=True)
class GroupEvidence:
    incident_id: int
    fingerprint: str

    def __str__(self) -> str:
        return f"EV-GRP-{self.incident_id}-{self.fingerprint}"


@dataclass(frozen=True)
class MarkerEvidence:
    marker_id: int

    def __str__(self) -> str:
        return f"EV-MRK-{self.marker_id}"


@dataclass(frozen=True)
class DocumentChunkEvidence:
    """A chunk of a knowledge base document (OPS-40), in the active embedding
    configuration. `chunk_index` is the chunk's position, counted from 0."""

    document_id: int
    chunk_index: int

    def __str__(self) -> str:
        return f"EV-DOC-{self.document_id}#c{self.chunk_index}"


@dataclass(frozen=True)
class IncidentEvidence:
    """A whole incident, cited as a similar past incident (OPS-41). The number is
    the one in its INC- code (EV-INC-10011 is INC-10011), as in the spec's example."""

    number: int

    @property
    def external_ref(self) -> str:
        return f"INC-{self.number}"

    def __str__(self) -> str:
        return f"EV-INC-{self.number}"


@dataclass(frozen=True)
class ToolCallEvidence:
    """What an external MCP tool answered (OPS-71): row `call_id` of
    mcp_tool_calls, with its redacted result."""

    call_id: int

    def __str__(self) -> str:
        return f"EV-TOOL-{self.call_id}"


EvidenceRef = (
    LogEvidence
    | GroupEvidence
    | MarkerEvidence
    | DocumentChunkEvidence
    | IncidentEvidence
    | ToolCallEvidence
)

_NUMBER = r"[1-9]\d{0,9}"  # no leading zeros, so each ID has exactly one spelling
_LOG = rf"EV-LOG-(?P<file>{_NUMBER}):(?P<line>{_NUMBER})"
_GROUP = rf"EV-GRP-(?P<incident>{_NUMBER})-(?P<fingerprint>[0-9a-f]{{{FINGERPRINT_LENGTH}}})"
_MARKER = rf"EV-MRK-(?P<marker>{_NUMBER})"
_DOC = rf"EV-DOC-(?P<document>{_NUMBER})#c(?P<chunk>0|{_NUMBER})"
_INCIDENT = rf"EV-INC-(?P<incident_number>{_NUMBER})"
_TOOL = rf"EV-TOOL-(?P<tool_call>{_NUMBER})"
_ANY = re.compile(rf"(?<![\w-])(?:{_LOG}|{_GROUP}|{_MARKER}|{_DOC}|{_INCIDENT}|{_TOOL})(?![\w:#-])")
MAX_INT = 2_147_483_647  # the database's integer limit


def log_evidence_id(log_file_id: int, line_no: int) -> str:
    return str(LogEvidence(log_file_id, line_no))


def group_evidence_id(incident_id: int, fingerprint: str) -> str:
    return str(GroupEvidence(incident_id, fingerprint))


def marker_evidence_id(marker_id: int) -> str:
    return str(MarkerEvidence(marker_id))


def document_chunk_evidence_id(document_id: int, chunk_index: int) -> str:
    return str(DocumentChunkEvidence(document_id, chunk_index))


def tool_call_evidence_id(call_id: int) -> str:
    return str(ToolCallEvidence(call_id))


def incident_evidence_id(external_ref: str) -> str:
    """'INC-10011' -> 'EV-INC-10011'. Raises InvalidEvidenceId for another code shape."""
    match = re.fullmatch(rf"INC-({_NUMBER})", external_ref)
    if match is None:
        raise InvalidEvidenceId(f"'{external_ref[:60]}' is not an INC- code.")
    return str(IncidentEvidence(int(match[1])))


def parse_evidence_id(text: str) -> EvidenceRef:
    """'EV-LOG-12:47' -> LogEvidence(12, 47). Raises InvalidEvidenceId."""
    match = _ANY.fullmatch(text.strip())
    if match is None:
        raise InvalidEvidenceId(f"'{text[:60]}' is not a valid evidence ID.")
    ref: EvidenceRef
    if match["file"] is not None:
        ref = LogEvidence(int(match["file"]), int(match["line"]))
        numbers = (ref.log_file_id, ref.line_no)
    elif match["document"] is not None:
        ref = DocumentChunkEvidence(int(match["document"]), int(match["chunk"]))
        numbers = (ref.document_id, ref.chunk_index)
    elif match["incident_number"] is not None:
        ref = IncidentEvidence(int(match["incident_number"]))
        numbers = (ref.number,)
    elif match["tool_call"] is not None:
        ref = ToolCallEvidence(int(match["tool_call"]))
        numbers = (ref.call_id,)
    elif match["marker"] is not None:
        ref = MarkerEvidence(int(match["marker"]))
        numbers = (ref.marker_id,)
    else:
        ref = GroupEvidence(int(match["incident"]), match["fingerprint"])
        numbers = (ref.incident_id,)
    if any(number > MAX_INT for number in numbers):
        raise InvalidEvidenceId(f"'{text[:60]}' is not a valid evidence ID.")
    return ref


def find_evidence_ids(text: str) -> list[str]:
    """Every evidence ID in a text, in order of appearance, without repeats."""
    return list(dict.fromkeys(match.group(0) for match in _ANY.finditer(text)))
