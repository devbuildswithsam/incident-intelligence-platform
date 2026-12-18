"""Tests for the chunker (OPS-39, ADR 0011 section 1). Plain Python, no database."""

import pytest

from app.core.config import get_settings
from app.preprocessing.chunking import Chunk, chunk_document

SAMPLES = get_settings().sample_data_dir / "documents"


def md(text: str, size: int = 1200, overlap: int = 200) -> list[Chunk]:
    return chunk_document([(1, text)], "markdown", size=size, overlap=overlap)


def assert_exact_slices(chunks: list[Chunk], pages: list[str]) -> None:
    for chunk in chunks:
        assert pages[chunk.page_index][chunk.char_start : chunk.char_end] == chunk.text


# --- Sections and heading paths ----------------------------------------------------------


def test_markdown_is_split_at_headings_with_heading_paths():
    text = (
        "Intro line.\n\n"
        "# Runbook\n\nAbout the runbook.\n\n"
        "## Restart\n\nHow to restart.\n\n"
        "### Checks\n\nWhat to check.\n\n"
        "## Rollback\n\nHow to roll back.\n"
    )
    chunks = md(text)

    assert [(c.section, c.text) for c in chunks] == [
        (None, "Intro line."),
        ("Runbook", "About the runbook."),
        ("Runbook > Restart", "How to restart."),
        ("Runbook > Restart > Checks", "What to check."),
        ("Runbook > Rollback", "How to roll back."),  # a sibling replaces "Restart"
    ]
    assert [c.index for c in chunks] == [0, 1, 2, 3, 4]
    assert all(c.page is None for c in chunks)  # page numbers are for PDFs only
    assert_exact_slices(chunks, [text])


def test_headings_inside_code_fences_do_not_count():
    text = "# Deploy\n\n```bash\n# not a heading, a shell comment\nkubectl rollout restart\n```\n"
    [chunk] = md(text)
    assert chunk.section == "Deploy"
    assert "# not a heading" in chunk.text


def test_a_heading_with_no_text_gets_no_chunk():
    chunks = md("# Title\n\n## Empty\n\n## Filled\n\nSome text.\n")
    assert [(c.section, c.text) for c in chunks] == [("Title > Filled", "Some text.")]


def test_a_code_block_with_blank_lines_stays_one_block():
    code = "```\nstep one\n\nstep two\n\nstep three\n```"
    text = f"# Fix\n\nBefore.\n\n{code}\n\nAfter.\n"
    # Chunks barely bigger than the code: split at its blank lines, it would be in pieces.
    chunks = md(text, size=len(code) + 10, overlap=0)
    assert len(chunks) == 2
    assert any(code in c.text for c in chunks)


def test_embedding_text_adds_the_heading_path():
    [chunk] = md("# Payments\n\n## Restart\n\nRestart the gateway.\n")
    assert chunk.embedding_text == "Payments > Restart\n\nRestart the gateway."
    [plain] = chunk_document([(1, "Just text.")], "txt", size=200, overlap=0)
    assert plain.embedding_text == "Just text."


# --- Sizes, splitting and overlap ---------------------------------------------------------


def paragraphs(count: int, words: int = 30) -> str:
    return "\n\n".join(" ".join(f"p{p}w{w}" for w in range(words)) + "." for p in range(count))


def test_chunks_respect_the_size_limit_and_pack_paragraphs():
    text = paragraphs(20)  # each paragraph is about 180 characters
    chunks = chunk_document([(1, text)], "txt", size=600, overlap=100)

    assert len(chunks) > 3
    assert all(len(c.text) <= 600 for c in chunks)
    assert all(c.section is None and c.page is None for c in chunks)
    # Several paragraphs share a chunk.
    assert "\n\n" in chunks[0].text
    assert_exact_slices(chunks, [text])
    # Together the chunks cover every word.
    joined = " ".join(c.text for c in chunks)
    assert all(f"p{p}w29." in joined for p in range(20))


def test_overlap_repeats_the_end_of_the_previous_chunk_at_a_word():
    text = paragraphs(10)
    chunks = chunk_document([(1, text)], "txt", size=500, overlap=120)

    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert current.char_start < previous.char_end  # they overlap
        assert previous.char_end - current.char_start <= 120
        assert current.char_start == 0 or text[current.char_start - 1].isspace()  # a whole word
        assert previous.text.endswith(text[current.char_start : previous.char_end])


def test_no_overlap_when_it_is_zero():
    chunks = chunk_document([(1, paragraphs(10))], "txt", size=500, overlap=0)
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert current.char_start >= previous.char_end


def test_overlap_never_crosses_a_heading():
    body = paragraphs(6)
    text = f"# One\n\n{body}\n\n# Two\n\n{body}\n"
    chunks = md(text, size=500, overlap=150)

    two = [c for c in chunks if c.section == "Two"]
    first_of_two = two[0]
    assert text[: first_of_two.char_start].rstrip().endswith("# Two")  # starts after the heading
    assert all(c.char_start > text.index("# Two") for c in two)


def test_a_huge_paragraph_is_split_at_sentence_ends():
    sentence = "The pool was full and requests waited for a connection."  # 55 characters
    text = " ".join([sentence] * 40)  # one paragraph of about 2,200 characters
    chunks = chunk_document([(1, text)], "txt", size=400, overlap=100)

    assert len(chunks) > 5
    assert all(len(c.text) <= 400 for c in chunks)
    assert all(c.text.endswith(".") for c in chunks)  # cut after a sentence
    assert_exact_slices(chunks, [text])


def test_a_huge_word_is_cut_at_the_limit():
    text = "x" * 1000
    chunks = chunk_document([(1, text)], "txt", size=300, overlap=50)
    assert all(len(c.text) <= 300 for c in chunks)
    assert "".join(c.text for c in chunks).count("x") >= 1000  # nothing lost


# --- Pages --------------------------------------------------------------------------------


def test_pdf_chunks_keep_page_numbers_and_never_span_pages():
    pages = [(1, paragraphs(3)), (2, "Page two text."), (3, paragraphs(4))]
    chunks = chunk_document(pages, "pdf", size=400, overlap=80)

    assert {c.page for c in chunks} == {1, 2, 3}
    assert [c.text for c in chunks if c.page == 2] == ["Page two text."]
    assert all(c.section is None for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert_exact_slices(chunks, [text for _, text in pages])
    # The first chunk of each page has no overlap from the previous page.
    for page_number in (2, 3):
        first = next(c for c in chunks if c.page == page_number)
        assert first.char_start == 0


def test_empty_or_blank_pages_give_no_chunks():
    assert chunk_document([(1, "   \n\n  ")], "txt", size=300, overlap=0) == []
    assert chunk_document([], "pdf", size=300, overlap=0) == []


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (300, -1), (300, 151)])
def test_bad_sizes_are_refused(size, overlap):
    with pytest.raises(ValueError):
        chunk_document([(1, "text")], "txt", size=size, overlap=overlap)


# --- The real samples ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["sop-payment-gateway-db-pool.md", "sop-tls-certificate-renewal.md"]
)
def test_sample_sops_chunk_cleanly_with_the_default_settings(name):
    text = (SAMPLES / name).read_text(encoding="utf-8")
    chunks = md(text)

    assert len(chunks) >= 3
    assert all(0 < len(c.text) <= 1200 for c in chunks)
    assert all(c.section and c.section.startswith("SOP-") for c in chunks)
    assert_exact_slices(chunks, [text])
    # Deterministic: the same input gives the same chunks.
    assert md(text) == chunks
