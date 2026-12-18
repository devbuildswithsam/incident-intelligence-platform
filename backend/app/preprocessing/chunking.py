"""Cut a document's redacted text into chunks for search (ADR 0011, OPS-39).

    chunk_document(pages, "markdown", size=1200, overlap=200)  ->  [Chunk, ...]

A chunk is a short piece of a document (a few paragraphs). We search chunks,
not whole documents, so an answer can cite the exact part. The rules
(`md-headings-v1`, see CHUNKING_STRATEGY_VERSION in app/core/config.py):

1. **Sections.** Markdown is split at each heading (`#` to `######`); each
   section remembers its heading path ("Runbook > Restart > Checks").
   Headings inside fenced code blocks don't count. A heading with no text
   under it gets no chunk of its own (a nested heading's path still names it).
   A PDF gives one section per page, so a chunk never spans two pages. A TXT
   file is one section.
2. **Blocks.** Each section is split into paragraphs (blank lines between
   them). A fenced code block stays one block, so a command isn't cut in half.
3. **Packing.** Blocks are packed into chunks of at most `size` characters.
   A block that is too big on its own is split at sentence ends, and if a
   sentence is still too big, at a space (or, failing that, at the limit).
4. **Overlap.** Each chunk after the first in a section starts with up to
   `overlap` characters from the end of the previous chunk, cut at a word
   boundary. The overlap never crosses a heading or a page.

Every chunk is an exact slice of its page's text: `page_text[char_start:char_end]`
is the chunk's `text`. So a citation can always point at the original spot.

The text is untrusted data: this module only measures and slices it, it never
interprets it. Whoever changes these rules must bump CHUNKING_STRATEGY_VERSION.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
FENCE = re.compile(r"^[ \t]*(```|~~~)")
BLANK_LINE = re.compile(r"\n[ \t]*\n")
# A sentence ends with . ! or ? followed by whitespace.
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
PATH_SEPARATOR = " > "


@dataclass(frozen=True)
class Chunk:
    index: int  # 0, 1, 2 ... across the whole document
    text: str  # exactly page_text[char_start:char_end]
    section: str | None  # heading path, e.g. "Restart > Checks" (Markdown only)
    page: int | None  # page number (PDF only)
    page_index: int  # which entry of `pages` it came from (0-based)
    char_start: int  # offsets in that page's text
    char_end: int

    @property
    def embedding_text(self) -> str:
        """What is embedded: the heading path helps say what the text is about."""
        return f"{self.section}\n\n{self.text}" if self.section else self.text


@dataclass(frozen=True)
class _Section:
    path: str | None
    start: int
    end: int


Span = tuple[int, int]


def chunk_document(
    pages: Sequence[tuple[int, str]], file_type: str, *, size: int, overlap: int
) -> list[Chunk]:
    """Chunk a document given as (page_number, redacted text) pairs.

    `file_type` is "markdown", "pdf" or "txt". `overlap` must be less than
    half of `size` (the settings check this).
    """
    if size < 1 or overlap < 0 or overlap * 2 > size:
        raise ValueError("Need size >= 1 and 0 <= overlap <= size / 2.")
    chunks: list[Chunk] = []
    for page_index, (page_number, text) in enumerate(pages):
        if file_type == "markdown":
            sections = list(_markdown_sections(text))
        else:
            sections = [_Section(None, 0, len(text))]
        page = page_number if file_type == "pdf" else None
        for section in sections:
            for start, end in _pack(text, section, size, overlap):
                chunks.append(
                    Chunk(
                        index=len(chunks),
                        text=text[start:end],
                        section=section.path,
                        page=page,
                        page_index=page_index,
                        char_start=start,
                        char_end=end,
                    )
                )
    return chunks


# --- 1. Sections -----------------------------------------------------------------------


def _lines(text: str) -> Iterator[tuple[int, str]]:
    """(offset, line without its newline) for each line."""
    offset = 0
    for line in text.splitlines(keepends=True):
        yield offset, line.rstrip("\r\n")
        offset += len(line)


def _markdown_sections(text: str) -> Iterator[_Section]:
    """Split at headings outside code fences; each section is the text under one heading."""
    stack: list[tuple[int, str]] = []  # (level, title) of the current heading path
    path: str | None = None
    start = 0
    fence: str | None = None
    for offset, line in _lines(text):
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
        yield _Section(path, start, offset)  # the text before this heading
        level, title = len(heading.group(1)), heading.group(2).strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        path = PATH_SEPARATOR.join(t for _, t in stack)
        start = offset + len(line)
    yield _Section(path, start, len(text))


# --- 2. Blocks -------------------------------------------------------------------------


def _strip(text: str, start: int, end: int) -> Span | None:
    """The span without surrounding whitespace, or None if it is all whitespace."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else None


def _blocks(text: str, start: int, end: int) -> list[Span]:
    """Paragraphs of text[start:end]; a fenced code block is kept whole."""
    # Cut points: blank lines that are not inside a code fence.
    fences: list[Span] = []
    fence_start: int | None = None
    fence_marker: str | None = None
    offset = start
    for line in text[start:end].splitlines(keepends=True):
        match = FENCE.match(line)
        if match:
            if fence_marker is None:
                fence_marker, fence_start = match.group(1), offset
            elif match.group(1) == fence_marker and fence_start is not None:
                fences.append((fence_start, offset + len(line)))
                fence_marker = fence_start = None
        offset += len(line)
    if fence_marker is not None and fence_start is not None:  # an unclosed fence
        fences.append((fence_start, end))

    blocks: list[Span] = []
    block_start = start
    for gap in BLANK_LINE.finditer(text, start, end):
        if any(f_start <= gap.start() < f_end for f_start, f_end in fences):
            continue
        if span := _strip(text, block_start, gap.start()):
            blocks.append(span)
        block_start = gap.end()
    if span := _strip(text, block_start, end):
        blocks.append(span)
    return blocks


def _split_big(text: str, span: Span, limit: int) -> list[Span]:
    """Split a block longer than `limit` at sentence ends, then at spaces."""
    start, end = span
    if end - start <= limit:
        return [span]
    sentences: list[Span] = []
    sentence_start = start
    for match in SENTENCE_END.finditer(text, start, end):
        sentences.append((sentence_start, match.start()))
        sentence_start = match.end()
    sentences.append((sentence_start, end))

    pieces: list[Span] = []
    for s_start, s_end in sentences:
        while s_end - s_start > limit:  # one long sentence: cut at the last space
            cut = text.rfind(" ", s_start + 1, s_start + limit + 1)
            cut = cut if cut > s_start else s_start + limit
            if piece := _strip(text, s_start, cut):
                pieces.append(piece)
            s_start = cut
        if piece := _strip(text, s_start, s_end):
            pieces.append(piece)
    # Pack the sentences back together up to the limit.
    packed: list[Span] = []
    for piece in pieces:
        if packed and piece[1] - packed[-1][0] <= limit:
            packed[-1] = (packed[-1][0], piece[1])
        else:
            packed.append(piece)
    return packed


# --- 3 and 4. Packing with overlap -----------------------------------------------------


def _overlap_start(text: str, previous: Span, overlap: int) -> int | None:
    """Where the overlap taken from the previous chunk starts (at a word), or None."""
    previous_start, previous_end = previous
    if overlap <= 0:
        return None
    start = max(previous_start, previous_end - overlap)
    if start > previous_start and not text[start - 1].isspace():
        # We're inside a word: move forward to the start of the next word.
        space = next((i for i in range(start, previous_end) if text[i].isspace()), None)
        if space is None:
            return None
        start = space
    span = _strip(text, start, previous_end)
    return span[0] if span else None


def _pack(text: str, section: _Section, size: int, overlap: int) -> list[Span]:
    pieces = [
        piece
        for block in _blocks(text, section.start, section.end)
        # Each piece must fit after an overlap, so a chunk always makes progress.
        for piece in _split_big(text, block, size - overlap)
    ]
    chunks: list[Span] = []
    i = 0
    while i < len(pieces):
        start = pieces[i][0]
        if chunks:
            # Never let the overlap push the chunk over the size limit (long gaps
            # of blank lines between blocks count too).
            room = size - (pieces[i][1] - chunks[-1][1])
            overlap_from = _overlap_start(text, chunks[-1], min(overlap, room))
            if overlap_from is not None:
                start = overlap_from
        end = pieces[i][1]
        i += 1
        while i < len(pieces) and pieces[i][1] - start <= size:
            end = pieces[i][1]
            i += 1
        chunks.append((start, end))
    return chunks
