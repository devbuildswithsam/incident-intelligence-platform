"""Document text extraction and cleanup (OPS-38, ADR 0012).

Turns an uploaded knowledge-base file into clean text, **page by page**:

    extracted = extract_document(Path("sop.md"), "markdown")
    extracted.pages      # [Page(number=1, text="# Payment gateway ...")]
    extracted.extractor  # "text" or "pypdf"

- **PDF:** one Page per PDF page (numbered from 1), so a citation can say
  "page 3". Read with `pypdf` (BSD licence; ADR 0012). Repeated headers and
  footers ("ABC Technologies - Internal", "Page 2 of 7") are removed.
- **TXT and Markdown:** the whole file is one Page (number 1). Markdown is
  kept as Markdown: the chunker (OPS-39) splits it at its headings.

Cleanup never changes the words, only the whitespace and the page furniture:
line endings become "\\n", trailing spaces and control characters go, and runs
of blank lines shrink to one. Indentation is kept (it matters in Markdown
code blocks).

This module only reads text. Redaction runs on its output before anything is
stored (DocumentIngestion), so nothing here is ever sent to a provider.
Documents are untrusted data: their text is never treated as instructions.

Plain Python, no FastAPI: the API, the worker and the tests all use it.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from typing import Literal

FileType = Literal["pdf", "txt", "markdown"]

# How many lines at the top and bottom of a PDF page may be a header or footer.
EDGE_LINES = 2
# A line counts as a repeated header/footer when it is at a page edge on at
# least this share of the pages (and on at least 2 pages).
REPEATED_SHARE = 0.6

# "3", "- 3 -", "Page 3", "page 3 of 7", "3 / 7": a page number on its own.
PAGE_NUMBER = re.compile(r"^[\s\-–—]*(?:page\s*)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?[\s\-–—]*$", re.I)
# Control characters other than newline and tab (PDFs often contain some).
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
BLANK_RUN = re.compile(r"\n{3,}")
# Inside a PDF line, several spaces in a row are layout, not meaning.
SPACE_RUN = re.compile(r"[ \t]{2,}")


class ExtractionError(ValueError):
    """The file can't be turned into text (not the job's fault: the content's)."""


@dataclass(frozen=True)
class Page:
    number: int  # 1, 2, 3 ... (text files are one page)
    text: str


@dataclass(frozen=True)
class ExtractedDocument:
    pages: list[Page]
    extractor: str  # "pypdf" or "text"
    removed_lines: int = 0  # repeated header/footer and page number lines removed
    # The PDF's own title metadata, unredacted and unchecked (OPS-59): redact
    # it before using it (app/preprocessing/titles.py).
    metadata_title: str | None = None

    @property
    def char_count(self) -> int:
        return sum(len(page.text) for page in self.pages)


# --- Cleanup ----------------------------------------------------------------------------


def clean_text(text: str, *, collapse_spaces: bool = False) -> str:
    """Normalise whitespace without changing any words.

    `collapse_spaces` (for PDFs) also shrinks runs of spaces inside a line,
    which PDF layouts produce for columns and justified text.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    # NFC: "é" as one character, the way it was typed (PDFs often split it).
    text = unicodedata.normalize("NFC", CONTROL.sub("", text))
    lines = [line.rstrip() for line in text.split("\n")]
    if collapse_spaces:
        lines = [SPACE_RUN.sub(" ", line).strip() for line in lines]
    return BLANK_RUN.sub("\n\n", "\n".join(lines)).strip("\n")


def _signature(line: str, page_number: int) -> str:
    """A line with this page's own number hidden: on page 2, "Page 2 of 7" -> "page # of 7".

    Only the page number is hidden, not every number, so body lines such as
    "Step 1" and "Step 2" at the top of two pages don't look alike.
    """
    return re.sub(rf"(?<!\d){page_number}(?!\d)", "#", line.strip().lower(), count=1)


def _edges(lines: list[str]) -> Iterable[tuple[int, str]]:
    """(index, line) of the first and last EDGE_LINES non-empty lines."""
    filled = [(index, line) for index, line in enumerate(lines) if line.strip()]
    seen = set()
    for index, line in filled[:EDGE_LINES] + filled[-EDGE_LINES:]:
        if index not in seen:
            seen.add(index)
            yield index, line


def remove_page_furniture(pages: list[str]) -> tuple[list[str], int]:
    """Drop repeated headers/footers and bare page numbers at the page edges.

    A line is a header or footer if the same line (its page number ignored)
    sits at the top or bottom of most pages. A page-number line ("Page 3 of 7") at an
    edge goes even in a one-page PDF. Returns (pages, lines removed).
    """
    split = [page.split("\n") for page in pages]
    counts: Counter[str] = Counter()
    for number, lines in enumerate(split, start=1):
        counts.update({_signature(line, number) for _, line in _edges(lines)})
    needed = max(2, ceil(len(pages) * REPEATED_SHARE))
    repeated = {signature for signature, count in counts.items() if count >= needed}

    removed = 0
    cleaned = []
    for number, lines in enumerate(split, start=1):
        drop = {
            index
            for index, line in _edges(lines)
            if _signature(line, number) in repeated or PAGE_NUMBER.match(line)
        }
        removed += len(drop)
        cleaned.append("\n".join(line for index, line in enumerate(lines) if index not in drop))
    return cleaned, removed


# --- Extraction -------------------------------------------------------------------------


def extract_text_file(path: Path) -> ExtractedDocument:
    """A UTF-8 TXT or Markdown file: one page. A leading BOM is ignored."""
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ExtractionError("The file isn't valid UTF-8 text.") from error
    return ExtractedDocument(pages=[Page(1, clean_text(text))], extractor="text")


def _page_text(page) -> str:
    """One PDF page's text.

    pypdf's "layout" mode keeps the blank lines between paragraphs, which the
    chunker (OPS-39) splits on. For the rare page it can't lay out, the
    plain mode still gives the words.
    """
    try:
        return page.extract_text(extraction_mode="layout") or ""
    except Exception:  # pypdf's layout mode can fail on unusual fonts
        return page.extract_text() or ""


def _metadata_title(reader) -> str | None:
    """The /Title in the PDF's metadata, if any (a broken one is simply ignored)."""
    try:
        title = reader.metadata.title if reader.metadata else None
    except Exception:  # pypdf can fail on odd metadata; the title is optional
        return None
    if not title:
        return None
    return clean_text(str(title)) or None


def extract_pdf(path: Path, max_pages: int) -> ExtractedDocument:
    """Each PDF page's text, cleaned, with repeated headers and footers removed."""
    # Imported here so the rest of the module (and its tests) don't need pypdf.
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            # Many PDFs are "encrypted" with an empty password (only to stop
            # editing); those open. A real password can't be guessed.
            try:
                if not reader.decrypt(""):
                    raise ExtractionError("The PDF is protected by a password.")
            except (NotImplementedError, PyPdfError) as error:
                raise ExtractionError("The PDF is protected by a password.") from error
        count = len(reader.pages)
        if count > max_pages:
            raise ExtractionError(f"The PDF has {count} pages; the limit is {max_pages}.")
        raw = [_page_text(page) for page in reader.pages]
        metadata_title = _metadata_title(reader)
    except ExtractionError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, OSError) as error:
        # pypdf raises several kinds of errors for broken files.
        raise ExtractionError(f"The PDF can't be read ({type(error).__name__}).") from error

    texts, removed = remove_page_furniture([clean_text(text, collapse_spaces=True) for text in raw])
    pages = [Page(number, clean_text(text)) for number, text in enumerate(texts, start=1)]
    return ExtractedDocument(
        pages=pages, extractor="pypdf", removed_lines=removed, metadata_title=metadata_title
    )


def extract_document(path: Path, file_type: FileType, max_pages: int = 500) -> ExtractedDocument:
    """Extract and clean a document. Raises ExtractionError if it has no usable text."""
    extracted = extract_pdf(path, max_pages) if file_type == "pdf" else extract_text_file(path)
    if extracted.char_count == 0:
        hint = " It may be a scanned image (OCR isn't supported)." if file_type == "pdf" else ""
        raise ExtractionError(f"No text found in the document.{hint}")
    return extracted
