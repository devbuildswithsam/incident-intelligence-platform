"""A document's own title, found in its (redacted) text (OPS-59).

When someone uploads a document without typing a title, the file name used to
become the title: "sop-orion-queue.md" -> "sop orion queue". The document
usually says what it is much better itself:

- **Markdown:** the first `#` heading; if there is none, the first `##`.
  Headings inside code fences don't count.
- **PDF:** the title in the PDF's metadata, if it is a real title (not empty,
  not "Untitled", not a file name like "Microsoft Word - sop.docx");
  otherwise the first non-empty line of page 1, if it is short.
- **TXT:** the first non-empty line, if it is short.

"Short" means at most MAX_LINE_TITLE characters: a longer first line is a
sentence or a paragraph, not a title. `None` means "nothing usable": the
caller then keeps the file-name title.

**Always give this module redacted text** (and a redacted metadata title).
Then the title can't hold a secret. Clipping to the title limit happens here,
after redaction, so a cut can't split a secret into an unrecognisable half;
`drop_partial_placeholder()` removes a placeholder the cut split in two.

Documents are untrusted data: the title is only shown, never followed.
Plain Python, no FastAPI.
"""

import re

from app.preprocessing.chunking import FENCE, HEADING
from app.preprocessing.redaction import drop_partial_placeholder

# A first line longer than this is a sentence, not a title (TXT and PDF).
MAX_LINE_TITLE = 120
# Metadata titles that say nothing about the document.
_EMPTY_TITLES = {"untitled", "untitled document", "document", "title", "none", "null"}
# "Microsoft Word - sop.docx", "report.pdf": a file name, not a title.
_FILE_NAME = re.compile(r"(^microsoft \w+ - )|(\.(pdf|docx?|odt|rtf|txt|md|pptx?|xlsx?)$)", re.I)
_HAS_WORD = re.compile(r"\w")


def _tidy(text: str) -> str:
    """One line, single spaces."""
    return " ".join(text.split())


def clip_title(text: str, limit: int) -> str:
    """Shorten an (already redacted) title to `limit` characters at a word boundary."""
    text = _tidy(text)
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return drop_partial_placeholder(cut).rstrip() + "…"


def markdown_title(text: str) -> str | None:
    """The first level-1 heading outside code fences, else the first level-2 one."""
    second: str | None = None
    fence: str | None = None
    for line in text.splitlines():
        fence_match = FENCE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            continue
        if fence is not None:
            continue
        heading = HEADING.match(line)
        if heading is None:
            continue
        level, title = len(heading.group(1)), _tidy(heading.group(2))
        if not _HAS_WORD.search(title):
            continue
        if level == 1:
            return title
        if level == 2 and second is None:
            second = title
    return second


def first_line_title(text: str) -> str | None:
    """The first non-empty line, if it is short enough to be a title."""
    for line in text.splitlines():
        line = _tidy(line)
        if not line:
            continue
        return line if len(line) <= MAX_LINE_TITLE and _HAS_WORD.search(line) else None
    return None


def metadata_title(value: str | None) -> str | None:
    """A PDF metadata title, if it looks like a real title."""
    title = _tidy(value or "")
    if (
        len(title) < 3
        or title.lower() in _EMPTY_TITLES
        or _FILE_NAME.search(title)
        or not _HAS_WORD.search(title)
    ):
        return None
    return title


def find_title(
    file_type: str, first_page: str, metadata: str | None = None, limit: int = 200
) -> str | None:
    """The document's own title from its redacted first page (and PDF metadata), clipped.

    `file_type` is "markdown", "pdf" or "txt". Returns None when nothing fits.
    """
    if file_type == "markdown":
        title = markdown_title(first_page)
    elif file_type == "pdf":
        title = metadata_title(metadata) or first_line_title(first_page)
    else:
        title = first_line_title(first_page)
    if not title:
        return None
    clipped = clip_title(title, limit)
    return clipped if _HAS_WORD.search(clipped) else None
