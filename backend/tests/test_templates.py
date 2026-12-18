"""Tests for message templates and error grouping rules (OPS-21). No database needed."""

from datetime import UTC, datetime, timedelta

import pytest

from app.preprocessing.grouping import EntryInfo, IncidentWindow, counts_as_error, group_entries
from app.preprocessing.templates import MAX_TEMPLATE_LENGTH, message_template

# --- Templates ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "template"),
    [
        (
            "Timeout after 30000 ms for order ORD-1234567",
            "Timeout after <NUM> ms for order <ID>",
        ),
        (
            'ERROR:  could not extend file "base/16384/2601": No space left on device',
            "ERROR: could not extend file <STR>: No space left on device",
        ),
        ("Login rejected for li.gupta9@example.com", "Login rejected for <EMAIL>"),
        ("Login rejected for <EMAIL_12>", "Login rejected for <EMAIL>"),  # redacted text
        ("req 123e4567-e89b-12d3-a456-426614174000 failed", "req <UUID> failed"),
        ("connect to 10.12.0.5:5432 refused", "connect to <IP> refused"),
        ("GET https://api.example/v2/stock?page=3 failed", "GET <URL> failed"),
        (
            "Payment failed txn_id=TXN-98BC67 amount=42.10",
            "Payment failed txn_id=<VAR> amount=<VAR>",
        ),
        (
            "Job 7f80a273c278b9bf took 1.5s (retry 3 of 5)",
            "Job <ID> took <ID> (retry <NUM> of <NUM>)",
        ),
        ("Disk at 97% on /var/data", "Disk at <NUM> on /var/data"),
        ("Store S114 missed 3 heartbeats", "Store <ID> missed <NUM> heartbeats"),
        ("  extra   spaces\tcollapse ", "extra spaces collapse"),
        ("No digits here at all", "No digits here at all"),
    ],
)
def test_message_template(message, template):
    assert message_template(message) == template


def test_same_error_same_template():
    first = message_template("Authorisation A-1 timed out after 30000 ms (pool max=50, pending=12)")
    second = message_template(
        "Authorisation A-77 timed out after 30001 ms (pool max=50, pending=3)"
    )
    assert first == second


def test_long_messages_are_cut():
    assert len(message_template("word " * 1000)) == MAX_TEMPLATE_LENGTH - 1  # "word word ... word"


def test_long_messages_are_cut_between_words():
    # OPS-57: a value at the cut is left out whole, never cut in half.
    message = "x " * 490 + "auth Bearer abcdefGHIJKLmnopqrstuvwxyzABCDEFGHIJ done"
    template = message_template(message)
    assert len(template) <= MAX_TEMPLATE_LENGTH
    assert template.endswith("Bearer")
    assert message_template("y" * 1500) == "y" * MAX_TEMPLATE_LENGTH  # no space: cut anyway


# --- Which entries count as errors -----------------------------------------------------------

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)


def entry(n, message, level="ERROR", minutes=0, service="pos"):
    return EntryInfo(n, message, level, service, T0 + timedelta(minutes=minutes))


@pytest.mark.parametrize(
    ("level", "message", "counts"),
    [
        ("ERROR", "anything", True),
        ("FATAL", "anything", True),
        ("WARN", "anything", True),
        ("INFO", "request failed", False),  # the level says it's fine
        ("DEBUG", "error details", False),
        (None, "receipt header truncated", True),  # syslog: no level, but an error word
        (None, "BGP neighbor Down: hold time expired", True),
        (None, "Connection refused", True),
        (None, "Started Session 4 of User deploy.", False),
        (None, "(root) CMD (/usr/lib/sysstat/sa1 1 1)", False),
    ],
)
def test_counts_as_error(level, message, counts):
    assert counts_as_error(entry(1, message, level)) is counts


# --- Grouping, counts, times and spikes ------------------------------------------------------


def test_groups_by_template_service_and_level():
    entries = [
        entry(1, "Card 1 timed out after 30000 ms", minutes=5),
        entry(2, "Card 2 timed out after 30001 ms", minutes=1),
        entry(3, "Card 3 timed out after 30002 ms", minutes=9),
        entry(4, "Card 4 timed out after 30000 ms", service="other"),  # other service
        entry(5, "Card 5 timed out after 30000 ms", level="WARN"),  # other level
        entry(6, "All good", level="INFO"),  # not an error
    ]
    groups = group_entries(entries, IncidentWindow(None, None))

    assert [(g.count, g.service, g.level) for g in groups] == [
        (3, "pos", "ERROR"),
        (1, "other", "ERROR"),
        (1, "pos", "WARN"),
    ]
    top = groups[0]
    assert top.template == "Card <NUM> timed out after <NUM> ms"
    assert (top.first_seen, top.last_seen) == (T0 + timedelta(minutes=1), T0 + timedelta(minutes=9))
    assert top.sample_entry_ids == [1, 2, 3]
    assert not any(g.is_spike for g in groups)  # no incident start: no spikes


def test_samples_are_limited_to_five():
    groups = group_entries([entry(n, "boom") for n in range(1, 20)], IncidentWindow(None, None))
    assert groups[0].count == 19
    assert groups[0].sample_entry_ids == [1, 2, 3, 4, 5]


# Logs cover 09:00-12:00; the incident runs 10:00-11:00 (minutes are relative to 10:00).
WINDOW = IncidentWindow(T0, T0 + timedelta(hours=1))
LOGS_START, LOGS_END = T0 - timedelta(hours=1), T0 + timedelta(hours=2)


def spikes(entries):
    groups = group_entries(entries, WINDOW, LOGS_START, LOGS_END)
    return {g.template: (g.count_before, g.count_during, g.is_spike) for g in groups}


def test_new_burst_during_the_incident_is_a_spike():
    burst = [entry(n, "pool exhausted", minutes=n) for n in range(1, 6)]
    assert spikes(burst) == {"pool exhausted": (0, 5, True)}


def test_steady_background_error_is_not_a_spike():
    # Every 10 minutes from 09:00 to 12:00, before, during and after.
    steady = [entry(n, "metrics push failed", minutes=-60 + 10 * n) for n in range(18)]
    # 10:00 and 11:00 both count: the window includes its end.
    assert spikes(steady) == {"metrics push failed": (6, 7, False)}


def test_rare_error_in_the_window_is_not_a_spike():
    # Never seen before, but only 3 times in a 3-hour incident. "Never before"
    # counts as once in the hour before, so 1/hour during isn't 3x more often.
    long_window = IncidentWindow(T0, T0 + timedelta(hours=3))
    rare = [entry(n, "rare hiccup", minutes=60 * n + 30) for n in range(3)]
    [group] = group_entries(rare, long_window, LOGS_START, T0 + timedelta(hours=3))
    assert (group.count_before, group.count_during, group.is_spike) == (0, 3, False)


def test_fewer_than_three_is_never_a_spike():
    assert spikes([entry(1, "twice", minutes=1), entry(2, "twice", minutes=2)])["twice"][2] is False


def test_errors_after_the_incident_do_not_count_as_during():
    after = [entry(n, "late error", minutes=90 + n) for n in range(5)]
    assert spikes(after)["late error"] == (0, 0, False)


def test_open_incident_uses_the_last_log_time_as_end():
    open_window = IncidentWindow(T0, None)
    burst = [entry(n, "still failing", minutes=100 + n) for n in range(10)]
    [group] = group_entries(burst, open_window, LOGS_START, LOGS_END)
    assert (group.count_during, group.is_spike) == (10, True)


def test_ranking_spikes_first_then_count():
    entries = [
        *[entry(n, "steady", minutes=-60 + 5 * n) for n in range(36)],  # 36, not a spike
        *[entry(100 + n, "burst", minutes=n) for n in range(10)],  # 10, a spike
        *[entry(200 + n, "small", minutes=-50 + 30 * n) for n in range(2)],
    ]
    groups = group_entries(entries, WINDOW, LOGS_START, LOGS_END)
    assert [g.template for g in groups] == ["burst", "steady", "small"]
