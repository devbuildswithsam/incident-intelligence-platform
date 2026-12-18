"""Tests for the log parsers (OPS-19). No database needed.

Two kinds of tests:
- small hand-written lines, one feature at a time, per parser
- every sample log in sample_data/logs, checked against its manifest
"""

import json
from datetime import UTC, datetime

import pytest

from app.core.config import get_settings
from app.preprocessing.parsers import BY_NAME, detect_parser
from app.preprocessing.parsers.base import is_continuation, normalise_level, parse_timestamp

SAMPLE_LOGS = get_settings().sample_data_dir / "logs"
MANIFEST = json.loads((SAMPLE_LOGS / "manifest.json").read_text(encoding="utf-8"))
SAMPLE_FILES = [file for incident in MANIFEST["incidents"].values() for file in incident["files"]]


def parse(parser_name: str, text: str):
    return list(BY_NAME[parser_name].parse(text.splitlines()))


# --- Helpers -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "level"),
    [
        ("warning", "WARN"),
        ("WARN", "WARN"),
        ("CRITICAL", "FATAL"),
        ("severe", "ERROR"),
        ("err", "ERROR"),
        ("TRACE", "DEBUG"),
        ("notice", "INFO"),
        ("LOG", "INFO"),
        ("loud", None),
        (30, None),
        (None, None),
    ],
)
def test_normalise_level(value, level):
    assert normalise_level(value) == level


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-10-02 03:20:41,157", datetime(2026, 10, 2, 3, 20, 41, 157000, tzinfo=UTC)),
        ("2026-10-06T10:18:28.913Z", datetime(2026, 10, 6, 10, 18, 28, 913000, tzinfo=UTC)),
        ("2026-10-02T02:27:56.131117+00:00", datetime(2026, 10, 2, 2, 27, 56, 131117, tzinfo=UTC)),
        ("2026-10-02T02:27:56.123456789Z", datetime(2026, 10, 2, 2, 27, 56, 123456, tzinfo=UTC)),
        ("yesterday", None),
        ("", None),
        (1700000000, None),
    ],
)
def test_parse_timestamp(value, expected):
    assert parse_timestamp(value) == expected


def test_timestamp_with_offset_keeps_the_moment():
    parsed = parse_timestamp("2026-10-02T08:50:00+05:30")
    assert parsed == datetime(2026, 10, 2, 3, 20, tzinfo=UTC)


@pytest.mark.parametrize(
    ("line", "continues"),
    [
        ("\tat com.example.Foo.bar(Foo.java:12)", True),
        ("    stock = client.fetch_stock(store)", True),
        ("Caused by: java.io.IOException: disk full", True),
        ("Traceback (most recent call last):", True),
        ("java.io.IOException: No space left on device", True),
        ("NullPointerException", True),
        ("2026-10-02 03:20:41,157 ERROR boom", False),
        ("Server started", False),
    ],
)
def test_is_continuation(line, continues):
    assert is_continuation(line) is continues


# --- JSON lines ----------------------------------------------------------------------


def test_jsonl_fields_and_attributes():
    line = json.dumps(
        {
            "ts": "2026-10-06T10:18:28.913Z",
            "severity": "warning",
            "msg": "Slow response",
            "service": "label-printing",
            "hostname": "lbl-01",
            "logger": "c.a.Labels",
            "traceId": "abc123",
            "requestId": "req-1",
            "txn_id": "T-9",
            "duration_ms": 950,
            "thread": "exec-1",
        }
    )
    [entry] = parse("jsonl", line)

    assert entry.line_no == entry.end_line_no == 1
    assert entry.timestamp == datetime(2026, 10, 6, 10, 18, 28, 913000, tzinfo=UTC)
    assert entry.level == "WARN"
    assert entry.message == "Slow response"
    assert (entry.service, entry.host, entry.logger) == ("label-printing", "lbl-01", "c.a.Labels")
    assert (entry.trace_id, entry.request_id, entry.transaction_id) == ("abc123", "req-1", "T-9")
    assert entry.attributes == {"duration_ms": 950, "thread": "exec-1"}
    assert entry.raw == line


def test_jsonl_stack_trace_and_bad_lines():
    lines = "\n".join(
        [
            json.dumps({"level": "ERROR", "message": "boom", "stack_trace": "Traceback ...\nX"}),
            "not json at all",
            "[1, 2, 3]",
            "",
            json.dumps({"level": "LOUD", "message": "odd level"}),
        ]
    )
    entries = parse("jsonl", lines)

    assert [e.line_no for e in entries] == [1, 2, 3, 5]  # the blank line 4 has no entry
    assert entries[0].stack_trace == "Traceback ...\nX"
    # Lines that aren't JSON objects are kept as their raw text, not attached to line 1.
    assert entries[1].message == "not json at all"
    assert entries[1].level is None
    assert entries[3].level is None
    assert entries[3].attributes == {"level": "LOUD"}  # unknown level kept, not lost


# --- Text pattern --------------------------------------------------------------------

JAVA_LOG = """\
2026-10-02 03:20:40,001 INFO  [worker-1] c.a.Exporter [trace=aaa111 req=r-1] - Export started job=42
2026-10-02 03:20:41,157 ERROR [worker-1] c.a.Exporter [trace=bbb222 req=r-2] - Failed txn_id=T-77
java.io.IOException: No space left on device
\tat java.io.FileOutputStream.writeBytes(Native Method)
Caused by: java.lang.RuntimeException: disk
\t... 3 more
2026-10-02 03:20:42,000 WARNING Retrying soon
"""


def test_text_fields_ids_and_stack_trace():
    started, failed, retry = parse("text", JAVA_LOG)

    assert started.level == "INFO"
    assert started.logger == "c.a.Exporter"
    assert started.message == "Export started job=42"
    assert (started.trace_id, started.request_id) == ("aaa111", "r-1")
    assert started.attributes == {"thread": "worker-1", "fields": {"job": "42"}}
    assert started.timestamp == datetime(2026, 10, 2, 3, 20, 40, 1000, tzinfo=UTC)

    # The four stack-trace lines belong to the ERROR entry (lines 2-6).
    assert (failed.line_no, failed.end_line_no) == (2, 6)
    assert failed.transaction_id == "T-77"
    assert failed.stack_trace.splitlines()[0] == "java.io.IOException: No space left on device"
    assert len(failed.stack_trace.splitlines()) == 4
    assert failed.raw.count("\n") == 4

    assert (retry.line_no, retry.level, retry.message) == (7, "WARN", "Retrying soon")
    assert retry.logger is None


def test_text_lines_before_the_first_event_are_kept():
    entries = parse("text", "\tat orphan.Line(Foo.java:1)\n2026-10-02 03:20:40 INFO started\n")
    assert [(e.line_no, e.message) for e in entries] == [
        (1, "at orphan.Line(Foo.java:1)"),
        (2, "started"),
    ]


# --- Syslog --------------------------------------------------------------------------


def test_syslog_fields_and_levels():
    lines = """\
2026-10-02T02:28:22.131606+00:00 rpt-db-02 postgres[22551]: [8-1] LOG:  duration: 19.8 ms
2026-10-02T02:29:00.000000+00:00 rpt-db-02 postgres[22551]: ERROR:  could not extend file
2026-10-02T02:30:00Z rpt-db-02 logrotate: error: skipping "/var/log/x" user=root
2026-10-02T02:31:00Z rpt-db-02 printerd[7]: [WARN] paper low
2026-10-02T02:32:00Z rpt-db-02 systemd[1]: Started Session 4 of User deploy.
"""
    log, error, rotate, printer, systemd = parse("syslog", lines)

    assert log.timestamp == datetime(2026, 10, 2, 2, 28, 22, 131606, tzinfo=UTC)
    assert (log.host, log.service, log.level) == ("rpt-db-02", "postgres", "INFO")
    assert log.attributes["pid"] == 22551
    assert log.message.startswith("[8-1] LOG:")
    assert error.level == "ERROR"
    assert (rotate.service, rotate.level) == ("logrotate", "ERROR")
    assert "pid" not in rotate.attributes
    assert rotate.attributes["fields"] == {"user": "root"}
    assert printer.level == "WARN"
    assert systemd.level is None  # syslog lines don't always say; we don't guess


# --- Raw fallback and detection ------------------------------------------------------


def test_raw_parser_keeps_every_line():
    entries = parse("raw", "[2026-10-02 03:20:41] something ERROR happened\nplain text\n")
    assert [e.line_no for e in entries] == [1, 2]
    assert entries[0].timestamp == datetime(2026, 10, 2, 3, 20, 41, tzinfo=UTC)
    assert entries[0].level == "ERROR"
    assert (entries[1].timestamp, entries[1].level) == (None, None)


@pytest.mark.parametrize(
    ("text", "parser"),
    [
        ('{"message": "a"}\n{"message": "b"}\n', "jsonl"),
        ("2026-10-02 03:20:41,157 INFO hello\n\tat x.Y(Y.java:1)\n", "text"),
        ("2026-10-02T02:30:00Z host app[1]: hello\n", "syslog"),
        ("hello\nworld\n", "raw"),
        ("", "raw"),
        # Mostly unknown lines: below the 50% bar, so raw.
        ("2026-10-02 03:20:41 INFO a\nfoo\nbar\nbaz\n", "raw"),
    ],
)
def test_detection(text, parser):
    assert detect_parser(text.splitlines()).name == parser


# --- Every sample log ------------------------------------------------------------------


@pytest.mark.parametrize("file", SAMPLE_FILES, ids=lambda file: file["path"])
def test_sample_logs_parse_into_traceable_entries(file):
    path = SAMPLE_LOGS / file["path"]
    with path.open(encoding="utf-8") as handle:
        lines = handle.read().split("\n")
    if lines[-1] == "":
        lines.pop()  # the final newline doesn't start another line
    with path.open(encoding="utf-8") as handle:
        parser = detect_parser(handle)
    with path.open(encoding="utf-8") as handle:
        entries = list(parser.parse(handle))

    # The right format was detected.
    assert parser.name == file["format"]
    assert len(lines) == file["lines"]

    # Entries cover the file in order, without overlaps; together their raw
    # text is exactly the file's non-blank lines.
    for before, after in zip(entries, entries[1:], strict=False):
        assert before.end_line_no < after.line_no
    covered = [n for e in entries for n in range(e.line_no, e.end_line_no + 1)]
    assert covered == [n for n, line in enumerate(lines, 1) if line.strip()]
    for entry in entries:
        assert entry.raw.split("\n") == lines[entry.line_no - 1 : entry.end_line_no]

    # Every line the generator planted as evidence starts an entry.
    starts = {entry.line_no for entry in entries}
    assert set(file["key_lines"]) <= starts

    # Every entry has a timestamp; app logs (text, JSON) also a level and a trace id.
    assert all(entry.timestamp for entry in entries)
    if file["format"] in ("text", "jsonl"):
        assert all(entry.level and entry.trace_id for entry in entries)
    if file["format"] == "syslog":
        assert {entry.host for entry in entries} <= set(file["hosts"])
