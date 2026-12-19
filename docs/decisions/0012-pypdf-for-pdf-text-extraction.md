# 0012. pypdf for PDF text extraction (not PyMuPDF)

- **Status:** Accepted
- **Date:** 2026-12-04
- **Jira:** OPS-38

## Context

The knowledge base (P4) accepts PDF, TXT and Markdown documents: SOPs, past
RCA reports, guides. TXT and Markdown are plain UTF-8 text, which Python reads
on its own. PDF is not: its text is spread over drawing instructions, fonts
and page objects, and needs a library to get it back.

What we need from that library:

- the text **page by page**, so a citation can say "page 3" (ADR 0011: one section per page)
- the blank lines between paragraphs, because the chunker splits on them
- a clear error for broken, password-protected or scanned (image-only) PDFs
- no network, no system packages, a small install, and a licence that fits the project

The story first named **PyMuPDF** (with pypdf as a fallback). PyMuPDF is fast
and very good at layout, but it is licensed under **AGPL-3.0** (or a paid
commercial licence). Incident Intelligence is **MIT** (see `LICENSE`). The AGPL requires
that anyone who runs a modified version as a network service offers its source
under the AGPL. Shipping it as a dependency would push those terms onto
everyone who self-hosts or builds on Incident Intelligence, which an MIT project should not
do. It is also a large binary wheel (tens of MB).

## Decision

Use **[pypdf](https://pypi.org/project/pypdf/)** (BSD-3-Clause), alone. No PyMuPDF.

- Pure Python, **no dependencies of its own**, a small wheel with no native code.
- `PdfReader(path).pages[n].extract_text(extraction_mode="layout")` gives each
  page's text and keeps the blank lines between paragraphs. If layout mode
  fails on an odd font, we fall back to its plain mode for that page.
- Encrypted PDFs with an empty password (common: "no editing") open; a real
  password gives a clear "protected by a password" error.
- A PDF with no text at all (a scan) fails with "No text found … It may be a
  scanned image (OCR isn't supported)".

Where it's used: `app/preprocessing/documents.py`, imported only by the
ingestion job. On top of pypdf, our own plain-Python cleanup normalises
whitespace and removes repeated headers/footers and page numbers.

**The sample PDF** (`sample_data/documents/rca-INC-10006-...pdf`) is written by
a ~100-line PDF writer of our own (`app/sample_docs/simple_pdf.py`), so no
PDF-*writing* library is added either. The output is deterministic, and a
test checks the committed file still matches it.

## Alternatives considered

- **PyMuPDF (fitz):** the best layout quality and speed, but AGPL-3.0 (see
  above) and a large binary wheel. Not acceptable for an MIT project as a
  required dependency. If someone needs it, it could be an optional,
  separately-installed extractor later, never the default.
- **pdfminer.six / pdfplumber** (MIT): good layout analysis, but larger and
  slower than pypdf, and pypdf's layout mode already keeps the paragraphs we
  need.
- **Calling `pdftotext` (Poppler):** a system program, so a self-hoster has to
  install it, and it behaves differently on Windows. We want `uv sync` to be
  enough.
- **OCR (Tesseract)** for scanned PDFs: a large system dependency. Out of scope;
  scanned PDFs fail with a clear message.
- **reportlab / fpdf2** to write the sample PDF: an extra dev dependency for
  one three-page file of plain text. Our tiny writer is enough.

## Consequences

- One small runtime dependency (`pypdf`), BSD-licensed, no native code.
- Text quality is good for normal, text-based PDFs (exported from Word,
  Confluence, Google Docs). Complex layouts (multi-column, tables) come out
  readable but not perfectly ordered. That's acceptable for search; if it
  becomes a problem, revisit with pdfplumber, not PyMuPDF.
- Scanned PDFs are not supported (no OCR): the document is marked `failed`
  with the reason, and the file is kept.
- Very large PDFs are refused by `DOCUMENT_MAX_PAGES` (default 500), so one
  upload can't keep the worker busy for long.
