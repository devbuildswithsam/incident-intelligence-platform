"""The evidence check (OPS-62): what an investigation has to work with, and what's missing.

Pure Python, no database and no LLM: the investigation job collects the facts
(log files, warning/error lines, services, markers, documents) and this module
turns them into a verdict and a list of gaps.

    level "none"    nothing to analyse: no parsed logs and no timeline markers.
                    The investigation skips the AI analysis (no model call)
                    and says what to upload instead of guessing.
    level "thin"    something to analyse, but with known gaps (files still
                    parsing or unreadable, no warnings or errors at all, or a
                    service the logs blame that has no logs of its own).
    level "enough"  parsed logs with warnings or errors and no known gaps.

The gaps are shown in the report as "found by the evidence check", next to
the model's own missing-evidence list: they're facts about the uploads, not
guesses about the cause.

**Services the logs blame.** Error lines often name the next service in the
chain: `upstream order-api prematurely closed connection` (a proxy) or
`Call to pricing-service took 2300 ms` (a client). If no uploaded log comes
from that service, its logs are the obvious next thing to ask for. Only names
that look like service names (with a `-`, `_` or `.`, like `order-api`) count,
so plain words ("upstream server") don't produce false gaps.
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Literal

Level = Literal["none", "thin", "enough"]

NONE: Level = "none"
THIN: Level = "thin"
ENOUGH: Level = "enough"

# Kinds of gap (stable keys, for tests and the UI).
NO_LOGS = "no_logs"
PENDING_FILES = "pending_files"
FAILED_FILES = "failed_files"
NO_ERRORS = "no_errors"
SERVICE_WITHOUT_LOGS = "service_without_logs"

MAX_SERVICE_GAPS = 5  # a noisy log shouldn't fill the report with gaps

# "upstream order-api", "upstream: http://order-api:8080/...", "upstream=order-api.internal"
_UPSTREAM = re.compile(r"\bupstream[\s:=\"']+(?:https?://)?([A-Za-z][\w.-]*)", re.IGNORECASE)
# "Call to pricing-service took", "calling inventory-svc", "request to auth.internal failed"
_CALL = re.compile(
    r"\b(?:call(?:ing)?|calls|requests?)\s+to\s+(?:https?://)?([A-Za-z][\w.-]*)", re.IGNORECASE
)
_PATTERNS = ((_UPSTREAM, "upstream"), (_CALL, "called service"))
_DOMAIN_SUFFIXES = (".internal", ".local", ".svc", ".cluster", ".example", ".com", ".net")


@dataclass(frozen=True)
class LogFileFact:
    name: str
    status: Literal["uploaded", "parsed", "failed"]


@dataclass(frozen=True)
class Gap:
    kind: str
    description: str
    how_to_get: str | None = None


@dataclass
class EvidenceCheck:
    level: Level
    parsed_files: int = 0
    pending_files: list[str] = field(default_factory=list)
    failed_files: list[str] = field(default_factory=list)
    error_lines: int = 0  # warning/error lines in the parsed logs
    error_groups: int = 0
    markers: int = 0
    knowledge_documents: int = 0  # ready documents in the knowledge base
    gaps: list[Gap] = field(default_factory=list)

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> "EvidenceCheck":
        values = dict(data)
        values["gaps"] = [Gap(**gap) for gap in data.get("gaps", [])]
        return cls(**values)

    def summary(self) -> str:
        """One line for "How it ran"."""
        parts = [f"{self.parsed_files} parsed log file(s)"]
        if self.pending_files:
            parts.append(f"{len(self.pending_files)} still parsing")
        if self.failed_files:
            parts.append(f"{len(self.failed_files)} unreadable")
        parts += [
            f"{self.error_groups} error group(s)",
            f"{self.markers} timeline marker(s)",
            f"{self.knowledge_documents} knowledge document(s)",
        ]
        gaps = f" {len(self.gaps)} gap(s) found." if self.gaps else " No gaps found."
        return f"Evidence: {self.level}. " + ", ".join(parts) + "." + gaps


def service_name(raw: str) -> str | None:
    """`order-api:8080` / `order-api.internal` -> `order-api`; None if it isn't a service name."""
    name = raw.strip(".-_/:").lower().split(":")[0]
    if ".svc" in name:  # Kubernetes: <service>.<namespace>.svc.cluster.local
        name = name.split(".svc")[0].split(".")[0]
    stripped = True
    while stripped:  # any order: auth.svc.cluster -> auth.svc -> auth
        stripped = False
        for suffix in _DOMAIN_SUFFIXES:
            if name.endswith(suffix):
                name, stripped = name[: -len(suffix)], True
    if not 3 <= len(name) <= 60 or not re.search(r"[-_.]", name):
        return None
    if re.fullmatch(r"[\d.]+", name):  # an IP address
        return None
    return name


def mentioned_services(messages: Iterable[str]) -> Counter[tuple[str, str]]:
    """(service, how it was named) -> number of lines naming it."""
    counts: Counter[tuple[str, str]] = Counter()
    for message in messages:
        seen = set()
        for pattern, role in _PATTERNS:
            for match in pattern.finditer(message):
                name = service_name(match.group(1))
                if name and name not in seen:
                    seen.add(name)
                    counts[(name, role)] += 1
    return counts


def _covered(name: str, services_with_logs: set[str]) -> bool:
    """A service has logs if a log's service or file name matches it (either way round)."""
    return any(name == s or name in s or s in name for s in services_with_logs)


def _file_stem(file_name: str) -> str:
    stem = file_name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    for suffix in (".jsonl", ".json", ".log", ".txt", ".gz"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
    return stem.lower()


def check_evidence(
    *,
    files: list[LogFileFact],
    error_messages: Iterable[str],
    services_with_logs: Iterable[str],
    error_groups: int,
    markers: int,
    knowledge_documents: int,
    affected_system: str | None = None,
) -> EvidenceCheck:
    """The verdict and the gaps. `error_messages`: the warning/error lines' messages."""
    parsed = [f for f in files if f.status == "parsed"]
    pending = [f.name for f in files if f.status == "uploaded"]
    failed = [f.name for f in files if f.status == "failed"]
    messages = list(error_messages)
    check = EvidenceCheck(
        level=ENOUGH,
        parsed_files=len(parsed),
        pending_files=pending,
        failed_files=failed,
        error_lines=len(messages),
        error_groups=error_groups,
        markers=markers,
        knowledge_documents=knowledge_documents,
    )
    system = affected_system or "the affected services"

    if not parsed:
        check.gaps.append(
            Gap(
                NO_LOGS,
                "No parsed log files: there is nothing to analyse yet."
                if not files
                else "None of the uploaded log files is parsed yet.",
                f"Upload the logs of {system} from around the time the incident started.",
            )
        )
    if pending:
        check.gaps.append(
            Gap(
                PENDING_FILES,
                f"{len(pending)} log file(s) still being parsed were left out: "
                f"{', '.join(pending)}.",
                "Wait until parsing has finished, then investigate again.",
            )
        )
    if failed:
        check.gaps.append(
            Gap(
                FAILED_FILES,
                f"{len(failed)} log file(s) couldn't be parsed: {', '.join(failed)}.",
                "Check the file's format on the Logs tab, or upload it as plain text.",
            )
        )
    if parsed and error_groups == 0:
        check.gaps.append(
            Gap(
                NO_ERRORS,
                "The parsed logs contain no warnings or errors.",
                "Check that the logs cover the incident's time range, or add the logs of "
                "the services that failed.",
            )
        )

    covered = {s.lower() for s in services_with_logs} | {_file_stem(f.name) for f in parsed}
    service_gaps = [
        (name, role, count)
        for (name, role), count in mentioned_services(messages).most_common()
        if not _covered(name, covered)
    ]
    reported: set[str] = set()
    for name, role, count in service_gaps:
        if name in reported or len(reported) >= MAX_SERVICE_GAPS:
            continue
        reported.add(name)
        check.gaps.append(
            Gap(
                SERVICE_WITHOUT_LOGS,
                f"No logs from {name}, which {count} warning/error line(s) name as the {role}.",
                f"Add {name}'s application logs from around the incident; its metrics or "
                "recent deployments would help too.",
            )
        )

    if not parsed and markers == 0:
        check.level = NONE
    elif check.gaps:
        check.level = THIN
    return check
