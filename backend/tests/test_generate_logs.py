"""Tests for the synthetic log generator (OPS-17). No database needed."""

import json
import re

import pytest

from app.core.config import get_settings
from app.sample_logs.generator import (
    DEFAULT_SEED,
    TEST_CARD_NUMBERS,
    GeneratedLogs,
    generate_logs,
    manifest_text,
)
from app.sample_logs.scenarios import SCENARIOS
from app.schemas.sample_data import SampleIncident
from app.scripts.generate_logs import main
from app.services.sample_data_service import load_sample_file

SAMPLE_DIR = get_settings().sample_data_dir
LOGS_DIR = SAMPLE_DIR / "logs"

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"\+1-555-01\d\d")
TOKEN = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+|tok_fake_[0-9a-f]{24}")
IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
DOC_IP = re.compile(r"\b(?:203\.0\.113|198\.51\.100)\.\d{1,3}\b")
CARD_LIKE = re.compile(r"\b\d{15,16}\b")

TEXT_LINE = re.compile(
    r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} (?:DEBUG|INFO |WARN |ERROR|FATAL) \[[^\]]+\] \S+ "
    r"\[trace=[0-9a-f]{32} req=[0-9a-f-]{36}\] - "
)
STACK_LINE = re.compile(r"^(?:\t(?:at |\.\.\. )|Caused by: |[\w.$]+(?:Exception|Error)\b)")
SYSLOG_LINE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}\+00:00 \S+ \S+\[\d+\]: ")
JSON_FIELDS = {"timestamp", "level", "service", "host", "logger", "trace_id", "request_id"}


@pytest.fixture(scope="module")
def incidents() -> list[SampleIncident]:
    return load_sample_file(SAMPLE_DIR / "incidents" / "incidents.json").incidents


@pytest.fixture(scope="module")
def generated(incidents: list[SampleIncident]) -> GeneratedLogs:
    return generate_logs(incidents, SCENARIOS, seed=DEFAULT_SEED)


def manifest_entries(generated: GeneratedLogs) -> dict[str, dict]:
    return generated.manifest["incidents"]  # type: ignore[return-value]


def test_every_sample_incident_has_at_least_one_log_file(incidents, generated):
    entries = manifest_entries(generated)
    assert set(entries) == {incident.external_ref for incident in incidents}
    for code, entry in entries.items():
        assert entry["files"], code
        for file in entry["files"]:
            assert file["path"].startswith(f"{code}/")
            assert generated.files[file["path"]].strip()


def test_same_seed_gives_the_same_bytes(incidents, generated):
    again = generate_logs(incidents, SCENARIOS, seed=DEFAULT_SEED)
    assert again.files == generated.files
    assert manifest_text(again.manifest) == manifest_text(generated.manifest)


def test_another_seed_gives_other_logs(incidents, generated):
    other = generate_logs(incidents, SCENARIOS, seed=7)
    assert other.files.keys() == generated.files.keys()
    assert all(other.files[path] != generated.files[path] for path in other.files)


def test_committed_logs_are_up_to_date(generated):
    """sample_data/logs/ must be exactly what the generator writes today."""
    hint = "Regenerate with: cd backend; uv run python -m app.scripts.generate_logs"
    on_disk = {p.relative_to(LOGS_DIR).as_posix() for p in LOGS_DIR.rglob("*") if p.is_file()}
    assert on_disk == {*generated.files, "manifest.json"}, hint
    for relative, content in generated.files.items():
        assert (LOGS_DIR / relative).read_bytes() == content.encode(), f"{relative}. {hint}"
    assert (LOGS_DIR / "manifest.json").read_bytes() == manifest_text(generated.manifest).encode()


def test_key_lines_point_at_the_planted_failure(generated):
    for code, entry in manifest_entries(generated).items():
        key_texts = []
        for file in entry["files"]:
            lines = generated.files[file["path"]].splitlines()
            assert len(lines) == file["lines"]
            assert all(1 <= number <= len(lines) for number in file["key_lines"])
            key_texts += [lines[number - 1] for number in file["key_lines"]]
        assert any(entry["signature"] in text for text in key_texts), code
        assert entry["planted_root_cause"]


def test_every_file_contains_fake_personal_data(generated):
    for path, content in generated.files.items():
        assert EMAIL.search(content), f"{path}: no email"
        assert PHONE.search(content), f"{path}: no phone number"
        assert TOKEN.search(content), f"{path}: no token"
    # Card numbers and client IPs appear in the web and payment logs.
    everything = "".join(generated.files.values())
    assert all(card in everything for card in TEST_CARD_NUMBERS)
    assert DOC_IP.search(everything)


def test_personal_data_is_obviously_fictional(generated):
    for path, content in generated.files.items():
        for email in EMAIL.findall(content):
            assert email.endswith(("@example.com", ".example")), f"{path}: {email}"
        for number in CARD_LIKE.findall(content):
            assert number in TEST_CARD_NUMBERS, f"{path}: {number}"
        for ip in IPV4.findall(content):
            assert ip.startswith(("10.", "203.0.113.", "198.51.100.")), f"{path}: {ip}"


def test_no_unfilled_placeholders(generated):
    """A forgotten f-prefix would leave "{fk.store()}" in the logs."""
    for path, content in generated.files.items():
        assert not re.search(r"\{(?:fk?|b)\.", content), path


def test_each_format_is_well_formed_and_in_time_order(generated):
    for entry in manifest_entries(generated).values():
        for file in entry["files"]:
            lines = generated.files[file["path"]].splitlines()
            times = []
            for line in lines:
                if file["format"] == "jsonl":
                    record = json.loads(line)
                    assert record.keys() >= JSON_FIELDS, file["path"]
                    times.append(record["timestamp"])
                elif file["format"] == "text":
                    if TEXT_LINE.match(line):
                        times.append(line[:23])
                    else:
                        assert STACK_LINE.match(line), f"{file['path']}: {line}"
                else:
                    assert SYSLOG_LINE.match(line), f"{file['path']}: {line}"
                    times.append(line[:26])
            assert times == sorted(times), file["path"]


def test_a_scenario_is_required_for_every_incident(incidents):
    with pytest.raises(ValueError, match="No log scenario for INC-"):
        generate_logs(incidents, {}, seed=1)


def test_command_writes_the_files(tmp_path, capsys):
    assert main(["--seed", "7", "--out", str(tmp_path)]) == 0

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    paths = [f["path"] for entry in manifest["incidents"].values() for f in entry["files"]]
    assert all((tmp_path / path).is_file() for path in paths)
    assert manifest["seed"] == 7
    assert "Wrote 25 log files" in capsys.readouterr().out
