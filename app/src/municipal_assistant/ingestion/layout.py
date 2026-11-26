"""Layout data captured while the PDF is open: text lines and candidate tables.

Everything is turned into plain data here, so the structure stage
(extraction.py) runs without the PDF and is easy to test.
"""

from dataclasses import dataclass

import pymupdf

from municipal_assistant.ingestion.text_layer import Box, vertical_overlap

_BOLD_FLAG = 16  # MuPDF span flag bit for bold text
MIN_BOLD_SHARE = 0.6
MIN_TABLE_FILL = 0.7  # real tables have almost every cell filled; column-styled prose does not

# Expand ligatures ("fi" instead of one glyph) and keep whitespace as written.
_TEXT_FLAGS = (
    pymupdf.TEXTFLAGS_RAWDICT | pymupdf.TEXT_PRESERVE_WHITESPACE
) & ~pymupdf.TEXT_PRESERVE_LIGATURES


@dataclass(frozen=True)
class TextLine:
    """One visual line of native text.

    Attributes:
        text: The characters left after exclusions (quarantine, tables).
        bbox: Box of the kept characters, in PDF points.
        size: Largest font size on the line.
        bold: True when most kept characters are bold.
        block: MuPDF block number, used to group lines into paragraphs.
    """

    text: str
    bbox: Box
    size: float
    bold: bool
    block: int


@dataclass(frozen=True)
class RawTable:
    """A table candidate from PyMuPDF `find_tables`, as cell strings."""

    bbox: Box
    rows: tuple[tuple[str, ...], ...]

    @property
    def column_count(self) -> int:
        return max((len(row) for row in self.rows), default=0)

    @property
    def fill_ratio(self) -> float:
        cells = [cell for row in self.rows for cell in row]
        return sum(1 for cell in cells if cell.strip()) / len(cells) if cells else 0.0

    @property
    def is_real(self) -> bool:
        """Heuristic: at least 2 x 2 cells and most of them filled.

        On the corpus, the 6 real native tables are 85-100 % filled; the false
        detections (paragraphs laid out in columns) are 25-50 % filled.
        """
        return len(self.rows) >= 2 and self.column_count >= 2 and self.fill_ratio >= MIN_TABLE_FILL


def _centre_inside(box: Box, areas: list[Box]) -> bool:
    x = (box[0] + box[2]) / 2
    y = (box[1] + box[3]) / 2
    return any(area[0] <= x <= area[2] and area[1] <= y <= area[3] for area in areas)


def extract_lines(page: pymupdf.Page, exclude: list[Box]) -> list[TextLine]:
    """Return the page's text lines, dropping characters whose centre lies in `exclude`.

    `exclude` holds the boxes of quarantined spans and of tables (whose text is
    extracted as cells instead).
    """
    lines: list[TextLine] = []
    # sort=True orders blocks top to bottom: browser-printed pages emit some blocks
    # (e.g. in-page navigation) out of visual order; the corpus pages are single-column.
    raw = page.get_text("rawdict", flags=_TEXT_FLAGS, sort=True)
    for block_number, block in enumerate(raw["blocks"]):
        if block.get("type") != 0:  # image blocks carry no text
            continue
        for line in block["lines"]:
            characters: list[str] = []
            boxes: list[Box] = []
            sizes: list[float] = []
            bold_count = 0
            for span in line["spans"]:
                span_bold = bool(span["flags"] & _BOLD_FLAG)
                for char in span["chars"]:
                    x0, y0, x1, y1 = (float(value) for value in char["bbox"])
                    box = (x0, y0, x1, y1)
                    if _centre_inside(box, exclude):
                        continue
                    characters.append(char["c"])
                    boxes.append(box)
                    sizes.append(float(span["size"]))
                    bold_count += span_bold
            text = "".join(characters).strip()
            if not text:
                continue
            visible = [box for box, char in zip(boxes, characters, strict=True) if char.strip()]
            area = visible or boxes
            lines.append(
                TextLine(
                    text=" ".join(text.split()),
                    bbox=(
                        min(box[0] for box in area),
                        min(box[1] for box in area),
                        max(box[2] for box in area),
                        max(box[3] for box in area),
                    ),
                    size=max(sizes),
                    bold=bold_count / len(characters) >= MIN_BOLD_SHARE,
                    block=block_number,
                )
            )
    return merge_same_baseline(lines)


def merge_same_baseline(lines: list[TextLine]) -> list[TextLine]:
    """Join consecutive lines of one block that sit on the same baseline.

    MuPDF splits a justified line into several "lines" when the word spacing is
    wide, which would otherwise come out as one word per line.
    """
    merged: list[TextLine] = []
    for line in lines:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.block == line.block
            and vertical_overlap(previous.bbox, line.bbox) >= 0.6
            and line.bbox[0] >= previous.bbox[2] - 1
        ):
            merged[-1] = TextLine(
                text=previous.text + " " + line.text,
                bbox=(
                    previous.bbox[0],
                    min(previous.bbox[1], line.bbox[1]),
                    line.bbox[2],
                    max(previous.bbox[3], line.bbox[3]),
                ),
                size=max(previous.size, line.size),
                bold=previous.bold and line.bold,
                block=line.block,
            )
        else:
            merged.append(line)
    return merged


_SOFT_HYPHEN = chr(0x00AD)


def clean_cell(cell: str | None) -> str:
    """Join a multi-line cell; a soft hyphen at a line end splits a word, elsewhere it is a hyphen."""
    text = (cell or "").replace(_SOFT_HYPHEN + "\n", "").replace(_SOFT_HYPHEN, "-")
    return " ".join(text.split())


def detect_tables(page: pymupdf.Page) -> list[RawTable]:
    """Return every table candidate PyMuPDF finds; filter with RawTable.is_real."""
    candidates = []
    for table in page.find_tables().tables:
        rows = tuple(tuple(clean_cell(cell) for cell in row) for row in table.extract())
        x0, y0, x1, y1 = (float(value) for value in table.bbox)
        candidates.append(RawTable(bbox=(x0, y0, x1, y1), rows=rows))
    return candidates
