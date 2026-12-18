"""Tests for a document's own title (OPS-59): the rules, without a database."""

import pytest

from app.preprocessing.redaction import Redactor
from app.preprocessing.titles import (
    MAX_LINE_TITLE,
    clip_title,
    find_title,
    first_line_title,
    markdown_title,
    metadata_title,
)

# --- Markdown -----------------------------------------------------------------------


def test_markdown_first_level_one_heading():
    text = "Intro line\n\n## Overview\n\n# SOP-MQ-11: Restarting the Orion order queue #\n"
    assert markdown_title(text) == "SOP-MQ-11: Restarting the Orion order queue"


def test_markdown_falls_back_to_first_level_two_heading():
    assert markdown_title("text\n\n### Deep\n\n## Steps  to   follow\n\n## Later") == (
        "Steps to follow"
    )


def test_markdown_ignores_headings_in_code_fences():
    text = "```bash\n# not a title, a comment\n```\n\n# Real title\n"
    assert markdown_title(text) == "Real title"


def test_markdown_without_heading():
    assert markdown_title("Just text.\n#hashtag is not a heading") is None
    assert find_title("markdown", "No headings here.") is None


# --- First line (TXT, PDF page 1) ---------------------------------------------------


def test_first_non_empty_line():
    assert first_line_title("\n\n  POS TERMINALS   IN OFFLINE MODE \nmore") == (
        "POS TERMINALS IN OFFLINE MODE"
    )


def test_long_first_line_is_not_a_title():
    assert first_line_title("x" * (MAX_LINE_TITLE + 1) + "\nShort line") is None
    assert first_line_title("x" * MAX_LINE_TITLE) == "x" * MAX_LINE_TITLE


def test_punctuation_only_line_is_not_a_title():
    assert first_line_title("-----\nTitle") is None
    assert first_line_title("") is None


# --- PDF metadata -------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [None, "", "  ", "Untitled", "ab", "Microsoft Word - sop.docx", "report-final.pdf", "---"],
)
def test_unhelpful_metadata_titles(value):
    assert metadata_title(value) is None


def test_pdf_prefers_good_metadata_then_first_line():
    page = "Root cause analysis: Loyalty points\nmore text"
    assert find_title("pdf", page, "RCA-2026-014 Loyalty outage") == "RCA-2026-014 Loyalty outage"
    assert find_title("pdf", page, "Untitled") == "Root cause analysis: Loyalty points"
    assert find_title("pdf", page, None) == "Root cause analysis: Loyalty points"


def test_txt_uses_first_line():
    assert find_title("txt", "GUIDE: POS offline\n\nbody") == "GUIDE: POS offline"
    assert find_title("txt", "y" * 300) is None


# --- Clipping after redaction -------------------------------------------------------


def test_clip_title_at_word_boundary():
    title = "word " * 60  # 300 characters
    clipped = clip_title(title, 200)
    assert len(clipped) <= 200 and clipped.endswith("word…")


def test_clip_never_leaves_half_a_placeholder():
    # The redacted heading is long; the cut would land inside "<EMAIL_1>".
    secret = "ops.lead@abc-tech.example"
    heading = "a" * 190 + " " + secret + " more words"
    redacted = Redactor().redact(heading).text
    assert secret not in redacted
    clipped = clip_title(redacted, 200)
    assert len(clipped) <= 200
    assert "<EMAIL" not in clipped and "<" not in clipped
    assert clipped.endswith("…")


def test_clip_drops_a_split_placeholder_without_spaces():
    redacted = Redactor().redact("a" * 190 + "=ops.lead@abc-tech.example and more").text
    assert redacted.startswith("a" * 190 + "=<EMAIL_1>")
    clipped = clip_title(redacted, 200)  # the cut lands at "=<EMAIL_1"
    assert clipped == "a" * 190 + "=…"


def test_find_title_on_redacted_text_holds_no_secret():
    raw = "# Rotate token tok_fake_8Hq2Lm4Vx6Rt9Kp3 for ops.lead@abc-tech.example\n\nSteps"
    redacted = Redactor().redact(raw).text
    title = find_title("markdown", redacted)
    assert title is not None
    assert "tok_fake" not in title and "abc-tech.example" not in title
    assert "<EMAIL_1>" in title
