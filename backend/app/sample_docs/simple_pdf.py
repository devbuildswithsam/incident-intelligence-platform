"""A tiny PDF writer for the synthetic sample documents (OPS-38).

Writes plain text pages (Helvetica, one font size) as a valid PDF 1.4 file,
with an optional header and footer on every page. That's all the sample RCA
needs, so we don't add a PDF-writing library (ADR 0012). The output is
deterministic: no dates or random IDs, so the same input always gives
byte-for-byte the same file, and a test can check the committed PDF.

Only Latin-1 text is supported (the standard PDF fonts' encoding), which is
fine for our English samples.
"""

from dataclasses import dataclass

PAGE_WIDTH, PAGE_HEIGHT = 595, 842  # A4 in points (1/72 inch)
MARGIN = 72
FONT_SIZE = 11
LEADING = 15  # distance between lines


@dataclass(frozen=True)
class PdfPage:
    lines: list[str]


def _escape(text: str) -> str:
    """Text inside a PDF string literal: (, ) and \\ need a backslash."""
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _text_block(x: int, y: int, lines: list[str], size: int = FONT_SIZE) -> str:
    """A BT ... ET block: lines from (x, y) downwards."""
    out = [f"BT /F1 {size} Tf {LEADING} TL {x} {y} Td"]
    for index, line in enumerate(lines):
        out.append(("" if index == 0 else "T* ") + f"({_escape(line)}) Tj")
    out.append("ET")
    return "\n".join(out)


def _content(page: PdfPage, number: int, total: int, header: str, footer: str) -> bytes:
    blocks = []
    if header:
        blocks.append(_text_block(MARGIN, PAGE_HEIGHT - 40, [header], size=9))
    blocks.append(_text_block(MARGIN, PAGE_HEIGHT - MARGIN - 10, page.lines))
    if footer:
        text = footer.format(page=number, pages=total)
        blocks.append(_text_block(MARGIN, 36, [text], size=9))
    return "\n".join(blocks).encode("latin-1")


def build_pdf(pages: list[PdfPage], header: str = "", footer: str = "") -> bytes:
    """The PDF file's bytes. `footer` may use {page} and {pages}."""
    total = len(pages)
    # Object numbers: 1 catalog, 2 page tree, 3 font, then a page + its content per page.
    page_ids = [4 + 2 * index for index in range(total)]
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            f"<< /Type /Pages /Kids [{' '.join(f'{pid} 0 R' for pid in page_ids)}] "
            f"/Count {total} >>"
        ).encode(),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    for index, (page, page_id) in enumerate(zip(pages, page_ids, strict=True), start=1):
        stream = _content(page, index, total, header, footer)
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>"
        ).encode()
        objects[page_id + 1] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")  # 2nd line: "this file is binary"
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref = len(out)
    size = max(objects) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for number in range(1, size):
        out += f"{offsets[number]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
