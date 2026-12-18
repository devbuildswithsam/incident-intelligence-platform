"""Tests for document text extraction and cleanup (OPS-38). No database needed."""

import io
from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.core.config import get_settings
from app.preprocessing.documents import (
    ExtractionError,
    clean_text,
    extract_document,
    remove_page_furniture,
)
from app.preprocessing.redaction import Redactor
from app.sample_docs.simple_pdf import PdfPage, build_pdf
from app.scripts import generate_sample_pdf

DOCUMENTS = get_settings().sample_data_dir / "documents"
SAMPLE_PDF = DOCUMENTS / generate_sample_pdf.FILE_NAME
SAMPLES = [
    ("sop-payment-gateway-db-pool.md", "markdown"),
    ("sop-tls-certificate-renewal.md", "markdown"),
    ("guide-pos-offline-mode.txt", "txt"),
    (generate_sample_pdf.FILE_NAME, "pdf"),
]
# The fake personal data planted in the samples (sample_data/documents/manifest.json).
PLANTED = [
    "payments-oncall@abc-tech.example",
    "db-team@abc-tech.example",
    "netops-oncall@abc-tech.example",
    "pos-support@abc-tech.example",
    "priya.menon@abc-tech.example",
    "+1-555-0117",
    "+1-555-0142",
    "+1-555-0163",
    "tok_fake_3Hq8Lm2Vx9Rt5Kp1",
    "tok_fake_9Qm2Lx7Rv4Kp8Zt3",
    "ak_fake_5b1e9c77d2",
    "Loyalty-Rel-2026",
    "7f3a9c2e41b8",
]


def write(tmp_path: Path, name: str, content: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


# --- Cleanup ------------------------------------------------------------------------


def test_clean_text_normalises_whitespace_but_keeps_words_and_indentation():
    raw = "﻿Title  \r\n\r\n\r\n\r\n    indented code\x07\rlast\t\n\n"
    assert clean_text(raw) == "Title\n\n    indented code\nlast"


def test_clean_text_for_pdfs_collapses_layout_spaces():
    assert clean_text("  17:50      heap  91%  ", collapse_spaces=True) == "17:50 heap 91%"


def test_repeated_headers_footers_and_page_numbers_are_removed():
    bodies = ["Summary\nThe consumer stopped.", "Timeline\n18:05 crash", "Actions\nAlert added."]
    pages = [
        f"ACME (fictional) - Internal\n{body}\nConfidential - page {n}"
        for n, body in enumerate(bodies, start=1)
    ]
    cleaned, removed = remove_page_furniture(pages)
    assert cleaned == bodies
    assert removed == 6


def test_numbered_body_lines_are_not_mistaken_for_headers():
    # (Only the page's own number is ignored, so "Step 1" on page 1 and "Step 2"
    # on page 2 would still look alike: a rare case we accept.)
    pages = ["Step 3\nCheck the pool.\nEnd A", "Step 4\nRaise the pool.\nEnd B"]
    assert remove_page_furniture(pages) == (pages, 0)


def test_a_line_on_only_one_page_is_kept():
    pages = ["Intro heading\nText A", "Other heading\nText B", "Third\nText C"]
    assert remove_page_furniture(pages) == (pages, 0)


def test_a_bare_page_number_goes_even_on_a_single_page():
    assert remove_page_furniture(["Text\n- 1 -"]) == (["Text"], 1)


# --- Text files ---------------------------------------------------------------------


def test_markdown_is_one_page_and_stays_markdown():
    extracted = extract_document(DOCUMENTS / "sop-payment-gateway-db-pool.md", "markdown")
    assert [page.number for page in extracted.pages] == [1]
    assert extracted.extractor == "text"
    text = extracted.pages[0].text
    assert text.startswith("# SOP-PAY-07: Payment gateway database connection pool exhaustion")
    assert "   ```sql" in text  # indentation of the code block kept


def test_text_with_a_bom_is_read(tmp_path):
    path = write(tmp_path, "a.txt", "﻿hello\n".encode())
    assert extract_document(path, "txt").pages[0].text == "hello"


def test_invalid_utf8_is_an_extraction_error(tmp_path):
    with pytest.raises(ExtractionError, match="UTF-8"):
        extract_document(write(tmp_path, "a.txt", b"caf\xe9"), "txt")


def test_whitespace_only_text_has_nothing_to_extract(tmp_path):
    with pytest.raises(ExtractionError, match="No text"):
        extract_document(write(tmp_path, "a.md", b" \n\n\t\n"), "markdown")


# --- PDF ----------------------------------------------------------------------------


def test_sample_pdf_keeps_page_numbers_and_drops_header_and_footer():
    extracted = extract_document(SAMPLE_PDF, "pdf")

    assert extracted.extractor == "pypdf"
    assert [page.number for page in extracted.pages] == [1, 2, 3]
    assert extracted.removed_lines == 6  # 3 headers + 3 footers
    first, second, third = (page.text for page in extracted.pages)
    assert first.startswith("Root cause analysis: Loyalty points not credited")
    assert "OutOfMemoryError" in first
    assert second.startswith("3. Timeline (UTC)")
    assert third.startswith("5. Contributing factors")
    for text in (first, second, third):
        assert "Internal - Post-incident report" not in text
        assert "of 3" not in text
    # Paragraph breaks survive (the chunker splits on them).
    assert "\n\n4. Root cause\n\n" in second


def test_pdf_page_limit(tmp_path):
    path = write(tmp_path, "a.pdf", build_pdf([PdfPage(["one"]), PdfPage(["two"])]))
    with pytest.raises(ExtractionError, match="2 pages; the limit is 1"):
        extract_document(path, "pdf", max_pages=1)


def test_pdf_without_text_is_reported_as_possibly_scanned(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(ExtractionError, match="scanned"):
        extract_document(write(tmp_path, "a.pdf", buffer.getvalue()), "pdf")


def test_password_protected_pdf(tmp_path):
    writer = PdfWriter(clone_from=io.BytesIO(build_pdf([PdfPage(["secret text"])])))
    writer.encrypt(user_password="letmein", algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(ExtractionError, match="password"):
        extract_document(write(tmp_path, "a.pdf", buffer.getvalue()), "pdf")


def test_broken_pdf(tmp_path):
    path = write(tmp_path, "a.pdf", b"%PDF-1.4\nthis is not really a pdf\n")
    with pytest.raises(ExtractionError, match="PDF"):
        extract_document(path, "pdf")


# --- Sample documents ---------------------------------------------------------------


def test_committed_sample_pdf_matches_its_generator():
    # Regenerate with: uv run python -m app.scripts.generate_sample_pdf
    assert SAMPLE_PDF.read_bytes() == generate_sample_pdf.build()


def test_generator_is_deterministic():
    assert generate_sample_pdf.build() == generate_sample_pdf.build()


@pytest.mark.parametrize(("name", "file_type"), SAMPLES)
def test_samples_have_planted_pii_and_none_is_left_after_redaction(name, file_type):
    extracted = extract_document(DOCUMENTS / name, file_type)
    original = "\n".join(page.text for page in extracted.pages)
    redactor = Redactor()
    redacted = "\n".join(redactor.redact(page.text).text for page in extracted.pages)

    planted_here = [value for value in PLANTED if value in original]
    assert planted_here, f"{name} has no planted personal data"
    for value in planted_here:
        assert value not in redacted
    assert redactor.totals["email"] >= 1
