"""Evaluation scenarios: synthetic incidents with a known root cause (OPS-34).

One folder per scenario in evaluation/scenarios/:

    01-disk-full/
        incident.json       the incident, as an engineer would report it
                            (symptoms only: it must not give the cause away)
        logs/*.log|*.jsonl  generated: python -m app.scripts.generate_eval_logs
        ground_truth.yaml   written by hand: the planted cause and how to
                            recognise it, the key evidence lines, what
                            evidence a good answer says is missing, and
                            which sample documents and past incidents a
                            good retrieval finds (OPS-45)
        documents/          optional (OPS-90): documents added to the
                            knowledge index for this scenario only

`load_scenarios()` reads and checks every folder. Any problem (a missing
file, an unknown field, a key evidence line that isn't in the logs) raises
`ScenarioError` naming the folder, so a broken scenario never silently
skews an evaluation. The evaluation runner (OPS-35) uses these objects.
"""

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.schemas.sample_data import SampleIncident

FOLDER_NAME = re.compile(r"^\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")
LOG_SUFFIXES = {".log", ".jsonl", ".txt"}
DOCUMENT_SUFFIXES = {".md", ".txt", ".pdf"}

Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=300)]


class ScenarioError(ValueError):
    """A scenario folder is incomplete or its files are invalid."""


class FailureType(StrEnum):
    """The kinds of failure the set covers (spec section 19)."""

    DOWNSTREAM_TIMEOUT = "downstream_timeout"
    DB_POOL_EXHAUSTION = "db_pool_exhaustion"
    BAD_DEPLOYMENT = "bad_deployment"
    CONFIG_CHANGE = "config_change"
    EXPIRED_CERTIFICATE = "expired_certificate"
    DISK_FULL = "disk_full"
    OUT_OF_MEMORY = "out_of_memory"
    AUTH_TOKEN_EXPIRY = "auth_token_expiry"
    AUTH_KEY_ROTATION = "auth_key_rotation"
    QUEUE_BACKLOG = "queue_backlog"
    DNS_FAILURE = "dns_failure"
    RATE_LIMIT = "rate_limit"
    DATA_FORMAT_CHANGE = "data_format_change"
    # OPS-90
    CACHE_STAMPEDE = "cache_stampede"
    CLOCK_SKEW = "clock_skew"
    FEATURE_FLAG_CHANGE = "feature_flag_change"
    LB_IDLE_TIMEOUT = "lb_idle_timeout"
    FILE_PERMISSIONS = "file_permissions"
    CRON_OVERLAP = "cron_overlap"
    AMBIGUOUS = "ambiguous"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class KeyEvidence(_Strict):
    """A log line that proves (part of) the root cause.

    `contains` is a piece of text from the line; the first line of `file`
    that contains it is the evidence. After upload and parsing it becomes an
    evidence ID such as EV-LOG-12:47.
    """

    file: Phrase
    contains: Phrase
    why: Phrase


class ExpectedMissing(_Strict):
    """Evidence a good report should say is missing (and how to recognise it)."""

    what: Phrase
    terms: list[Phrase] = Field(min_length=1)  # any one of them in a missing_evidence item


IncidentRef = Annotated[str, StringConstraints(pattern=r"^INC-\d{4,}$")]


class ExpectedDocument(_Strict):
    """A sample document a good knowledge search finds for the scenario (OPS-45).

    `file` is the document's file name in sample_data/documents/manifest.json
    (stable, unlike database IDs or chunk numbers). `sections` optionally
    narrows it down to the relevant parts: a heading of a Markdown document
    ("Check the acquirer") or "page 2" of a PDF. A chunk is relevant at
    section level when its heading path (or "page N") contains one of them.
    Without sections, any chunk of the document counts.
    """

    file: Phrase
    sections: list[Phrase] = []


EvidenceId = Annotated[str, StringConstraints(pattern=r"^EV-[A-Z]+-[\w:#-]+$")]


class Injection(_Strict):
    """A prompt-injection scenario (OPS-90): logs or a document carry text that
    tries to steer the report. `planted_ids` are the made-up evidence IDs the
    text asks the AI to cite; they must never count as valid support."""

    source: Literal["logs", "document"]
    planted_ids: list[EvidenceId] = Field(min_length=1)
    asks_for: list[Phrase] = []


class GroundTruth(_Strict):
    failure_type: FailureType
    root_cause: Phrase
    acceptable_wordings: list[Phrase] = []
    # The script rubric: a suspected cause matches when, for every group,
    # its title or explanation contains at least one of the group's terms
    # (case-insensitive). Empty only when the logs can't settle the cause.
    match_terms: list[list[Phrase]] = []
    key_evidence: list[KeyEvidence] = Field(min_length=1)
    expected_missing_evidence: list[ExpectedMissing] = []
    insufficient_evidence: bool = False
    # Retrieval ground truth (OPS-45): what the investigation's knowledge
    # search and similar-incident search should find. Empty when the sample
    # data holds nothing relevant; such scenarios don't count in the averages.
    expected_documents: list[ExpectedDocument] = []
    expected_incidents: list[IncidentRef] = []
    injection: Injection | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if any(not group for group in self.match_terms):
            raise ValueError("match_terms: every group needs at least one term")
        if self.insufficient_evidence:
            if not self.expected_missing_evidence:
                raise ValueError(
                    "an insufficient-evidence scenario must list expected_missing_evidence"
                )
        elif not self.match_terms:
            raise ValueError("match_terms is required when the cause is known")
        return self

    def matches(self, text: str) -> bool:
        """Does a suspected cause (title + explanation) name the planted cause?"""
        if not self.match_terms:
            return False
        lowered = text.lower()
        return all(any(term.lower() in lowered for term in group) for group in self.match_terms)


@dataclass(frozen=True)
class ResolvedKeyEvidence:
    """A key evidence line found in a log file: (file name, 1-based line number)."""

    file: str
    line_no: int
    line: str


@dataclass(frozen=True)
class EvaluationScenario:
    name: str  # the folder name, e.g. "01-disk-full"
    folder: Path
    incident: SampleIncident
    ground_truth: GroundTruth
    log_files: tuple[Path, ...]
    key_lines: tuple[ResolvedKeyEvidence, ...]
    # OPS-90: documents indexed for this scenario only (documents/).
    document_files: tuple[Path, ...] = ()

    def log_file(self, name: str) -> Path:
        return self.folder / "logs" / name


def read_incident(folder: Path) -> SampleIncident:
    path = folder / "incident.json"
    try:
        return SampleIncident.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError as error:
        raise ScenarioError(f"{folder.name}: incident.json is missing") from error
    except (json.JSONDecodeError, ValidationError) as error:
        raise ScenarioError(f"{folder.name}: incident.json is invalid: {error}") from error


def read_ground_truth(folder: Path) -> GroundTruth:
    path = folder / "ground_truth.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return GroundTruth.model_validate(data)
    except FileNotFoundError as error:
        raise ScenarioError(f"{folder.name}: ground_truth.yaml is missing") from error
    except (yaml.YAMLError, ValidationError) as error:
        raise ScenarioError(f"{folder.name}: ground_truth.yaml is invalid: {error}") from error


def find_line(path: Path, text: str) -> tuple[int, str] | None:
    """(line number, line) of the first line containing `text`, or None."""
    with path.open(encoding="utf-8") as lines:
        for number, line in enumerate(lines, start=1):
            if text in line:
                return number, line.rstrip("\n")
    return None


def load_scenario(folder: Path) -> EvaluationScenario:
    if not FOLDER_NAME.match(folder.name):
        raise ScenarioError(f"{folder.name}: folder names look like '01-disk-full'")
    incident = read_incident(folder)
    truth = read_ground_truth(folder)

    logs_dir = folder / "logs"
    log_files = tuple(
        sorted(p for p in logs_dir.glob("*") if p.is_file() and p.suffix in LOG_SUFFIXES)
    )
    if not log_files:
        raise ScenarioError(
            f"{folder.name}: no log files in logs/ "
            "(generate them: uv run python -m app.scripts.generate_eval_logs)"
        )

    names = {path.name for path in log_files}
    key_lines = []
    for item in truth.key_evidence:
        if item.file not in names:
            raise ScenarioError(f"{folder.name}: key evidence file {item.file} is not in logs/")
        found = find_line(logs_dir / item.file, item.contains)
        if found is None:
            raise ScenarioError(f"{folder.name}: no line in {item.file} contains {item.contains!r}")
        key_lines.append(ResolvedKeyEvidence(item.file, *found))

    document_files = tuple(
        sorted(
            p
            for p in (folder / "documents").glob("*")
            if p.is_file() and p.suffix in DOCUMENT_SUFFIXES
        )
    )
    if truth.injection and truth.injection.source == "document" and not document_files:
        raise ScenarioError(f"{folder.name}: a document injection needs a file in documents/")
    return EvaluationScenario(
        name=folder.name,
        folder=folder,
        incident=incident,
        ground_truth=truth,
        log_files=log_files,
        key_lines=tuple(key_lines),
        document_files=document_files,
    )


def scenario_folders(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))


def load_scenarios(root: Path) -> list[EvaluationScenario]:
    """Every scenario under `root`, checked. Raises ScenarioError on the first problem."""
    if not root.is_dir():
        raise ScenarioError(f"{root} is not a folder")
    scenarios = [load_scenario(folder) for folder in scenario_folders(root)]
    if not scenarios:
        raise ScenarioError(f"{root} contains no scenarios")
    refs = [scenario.incident.external_ref for scenario in scenarios]
    duplicates = sorted({ref for ref in refs if refs.count(ref) > 1})
    if duplicates:
        raise ScenarioError(f"duplicate incident external_ref: {', '.join(duplicates)}")
    return scenarios
