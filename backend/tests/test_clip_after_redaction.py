"""Redact first, then shorten (OPS-57).

A secret, e-mail, token or card number that crosses a length limit must not
be cut in half before redaction: the half that is left may no longer match
its pattern, and then it reaches the evidence pack and the LLM as it is.

Each case shows the old order (cut, then redact) leaking, and the fixed code
not leaking. All values are fake (see sample_data/README.md).
"""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.evidence.incident_profile import IncidentProfileFacts, build_incident_profile, clip
from app.evidence.knowledge_context import MAX_PASSAGE_CHARS, clip_passage, retrieval_query
from app.evidence.summary import IncidentFacts, build_summary
from app.evidence.timeline import (
    MAX_TITLE_LENGTH,
    ChangeMarker,
    IncidentTimes,
    build_timeline,
    short_title,
)
from app.preprocessing.redaction import Redactor, drop_partial_placeholder
from tests.test_error_grouping import api  # noqa: F401  (fixture)

START = datetime(2026, 3, 14, 9, 30, tzinfo=UTC)
SERVICE = "checkout-api"
PREFIX = "Change: "  # what the timeline puts before a change's message

EMAIL = "li.gupta9@example.com"
TOKEN = "tok_fake_9f8e7d6c5b4a3f2e1d0c"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTQyIn0.c2lnbmF0dXJlLWZha2UtMTIzNDU2"
# Each fake value with a part of it that must never show up in a pack.
SECRETS = [(EMAIL, "li.gupta9"), (TOKEN, "tok_fake_"), (JWT, "eyJ")]


def change_message(secret: str, title_offset: int = MAX_TITLE_LENGTH - 14) -> str:
    """A config-change line whose timeline title has `secret` starting at
    `title_offset`, so a 200-character cut goes right through it. Once
    redacted, the default title still fits the pack's 220 characters."""
    head = "Configuration reloaded by "
    filler = ("setting-ok-" * 40)[: title_offset - len(PREFIX) - len(head) - 1] + " "
    message = f"{head}{filler}{secret} applied"
    assert (PREFIX + message).index(secret) == title_offset
    return message


def incident_facts() -> IncidentFacts:
    return IncidentFacts(
        id=1,
        title="Checkout errors (synthetic)",
        description="",
        priority="P2",
        status="New",
        category="application",
        affected_system="checkout",
        environment="production",
        times=IncidentTimes(START, None, None),
    )


def changes(*messages: str) -> list[ChangeMarker]:
    return [
        ChangeMarker(f"EV-LOG-1:{n}", START - timedelta(minutes=n), message, SERVICE)
        for n, message in enumerate(messages, 1)
    ]


def pack_titles(*messages: str) -> list[str]:
    """The change titles in the evidence pack, built the way EvidenceService does."""
    facts = incident_facts()
    timeline = build_timeline(facts.times, [], changes(*messages), title_limit=None)
    summary = build_summary(facts, timeline, [], Redactor(), 12_000)
    titles = [e["title"] for e in summary.data["timeline"] if e["kind"] == "change"]
    assert all(title in summary.text for title in titles)
    return titles


# --- The helper -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("to=<EMAIL_", "to="),
        ("to=<EMAIL_12", "to="),
        ("to=<EM", "to="),
        ("a <", "a "),
        ("to=<EMAIL_1>", "to=<EMAIL_1>"),  # a whole placeholder stays
        ("pool <NUM> exhausted", "pool <NUM> exhausted"),
        ("a < b", "a < b"),
        ("x <*", "x <*"),
    ],
)
def test_drop_partial_placeholder(text, expected):
    assert drop_partial_placeholder(text) == expected


# --- Timeline titles in the evidence pack ------------------------------------------------


@pytest.mark.parametrize(("secret", "marker"), SECRETS)
def test_the_old_order_leaks_half_a_secret(secret, marker):
    """Before OPS-57: the timeline cut the title, then the summary redacted it."""
    title = short_title(PREFIX + change_message(secret) + f" ({SERVICE})")
    assert len(title) == MAX_TITLE_LENGTH
    assert marker in Redactor().redact(title).text  # the half was not recognised


@pytest.mark.parametrize(("secret", "marker"), SECRETS)
def test_no_half_secret_reaches_the_pack(secret, marker):
    [title] = pack_titles(change_message(secret))
    assert marker not in title
    assert "<" in title and title.endswith(f"applied ({SERVICE})")  # redacted, then whole


def test_a_long_title_is_cut_after_redaction_and_never_inside_a_placeholder():
    # Long enough to be cut in the pack too (220 characters): the placeholder
    # lands right on the cut, which must not leave "<EMAIL_" behind.
    [title] = pack_titles(change_message(EMAIL, 215))  # "<EMAIL_1>" at 215, cut at 219
    assert "li.gupta9" not in title
    assert title.endswith("…") and len(title) <= 220
    assert "<EMAIL" not in title  # the half placeholder was dropped


def test_placeholders_stay_consistent_across_the_pack():
    titles = pack_titles(change_message(EMAIL), change_message(EMAIL, 60))
    assert all("<EMAIL_1>" in title for title in titles)


def test_the_timeline_api_view_is_still_cut_to_the_title_length():
    # The engineers' view (GET /timeline) is unredacted by design, like the log viewer.
    def change_title(**options) -> str:
        events = build_timeline(
            incident_facts().times, [], changes(change_message(EMAIL)), **options
        )
        [title] = [event.title for event in events if event.kind == "change"]
        return title

    assert len(change_title()) == MAX_TITLE_LENGTH and change_title().endswith("…")
    assert EMAIL in change_title(title_limit=None)


# --- Incident profile and the knowledge search text ---------------------------------------

CARD = "4111 1111 1111 1111"  # a test card number, written in groups


def text_with_card_at(offset: int) -> str:
    text = ("payments slow " * 200)[:offset].rstrip() + " "
    return f"{text}{CARD} declined after retry"


def test_incident_profile_redacts_before_clipping():
    description = text_with_card_at(1490)  # MAX_DESCRIPTION is 1500
    # The old order: clipping first leaves "4111 1111", which is no card number.
    assert "4111" in Redactor().redact(clip(description, 1500)).text
    profile = build_incident_profile(
        IncidentProfileFacts("Checkout errors", "checkout", "application", description),
        Redactor(),
    )
    assert "4111" not in profile.text
    assert "4111" not in profile.embedding_text
    assert profile.redactions == {"card": 1}


def test_the_knowledge_search_text_is_redacted_before_it_is_clipped():
    description = text_with_card_at(390)  # the description is clipped to 400
    query = retrieval_query("Checkout errors", "checkout", description, [], Redactor())
    assert "4111" not in query


def test_clips_without_spaces_never_end_inside_a_placeholder():
    redacted = Redactor().redact("x" * 190 + "/" + EMAIL).text  # "xxx.../<EMAIL_1>"
    assert clip(redacted, 195) == "x" * 190 + "/…"
    passage = "y" * (MAX_PASSAGE_CHARS - 5) + "<EMAIL_1>"
    assert clip_passage(passage) == "y" * (MAX_PASSAGE_CHARS - 5) + "…"


# --- Through the API ---------------------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_timeline_and_evidence_summary_api(api):  # noqa: F811
    incident = api.post(
        "/api/incidents",
        json={
            "title": "Checkout errors (synthetic)",
            "priority": "P2",
            "affected_system": "checkout",
            "started_at": START.isoformat(),
        },
    ).json()
    rows = [
        {
            "timestamp": (START - timedelta(minutes=n)).isoformat(),
            "level": "INFO",
            "service": SERVICE,
            "message": change_message(secret),
        }
        for n, (secret, _) in enumerate(SECRETS, 1)
    ]
    rows.append(
        {
            "timestamp": START.isoformat(),
            "level": "ERROR",
            "service": SERVICE,
            "message": "Payment authorisation timed out",
        }
    )
    response = api.post(
        f"/api/incidents/{incident['id']}/logs",
        files={"file": ("app.jsonl", "\n".join(map(json.dumps, rows)).encode(), "text/plain")},
    )
    assert response.status_code == 201, response.text

    # The timeline API: the engineers' view, unredacted (like the log viewer), cut to 200.
    timeline = api.get(f"/api/incidents/{incident['id']}/timeline").json()
    change_titles = [e["title"] for e in timeline if e["kind"] == "change"]
    assert len(change_titles) == len(SECRETS)
    assert all(len(title) == MAX_TITLE_LENGTH for title in change_titles)

    # The evidence pack (what the LLM gets): redacted first, so no half secret.
    summary = api.get(f"/api/incidents/{incident['id']}/evidence-summary").json()
    for _, marker in SECRETS:
        assert marker not in summary["text"]
    pack_changes = [e for e in summary["data"]["timeline"] if e["kind"] == "change"]
    assert len(pack_changes) == len(SECRETS)
    assert all(e["title"].endswith(f"applied ({SERVICE})") for e in pack_changes)
    assert {"email", "token", "jwt"} <= set(summary["redaction_counts"])
