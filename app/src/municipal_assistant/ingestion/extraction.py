"""Structure stage: lines, tables and OCR text become ordered, cleaned elements.

Input is the PageData captured during the audit, already free of quarantined
text. Output is a DocumentContent: elements per page (headings, paragraphs,
tables, text recognised in images) plus the tables as rows, for chunking.

Rules calibrated on the corpus (see docs/extraction-eval.md):
- page furniture (browser header and footer, page counters, repeated
  footers) is removed by position and repetition;
- headings are lines clearly larger than the body text, or short bold lines
  standing alone;
- a table that continues on the next page joins the same group; a row split
  across the page break is merged back.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace

from municipal_assistant.ingestion.layout import RawTable, TextLine
from municipal_assistant.ingestion.ocr import OcrLine
from municipal_assistant.ingestion.text_layer import Box, vertical_overlap

SOFT_HYPHEN = chr(0x00AD)
FURNITURE_BAND = 0.03  # outermost share of the page height, where browsers print headers/footers
FURNITURE_ZONE = 0.08  # margin zone where lines repeated across pages are furniture
FURNITURE_MIN_SHARE = 0.5  # repeated on at least half of the pages (and at least 2)
HEADING_SIZE_STEP = 1.5  # points above the body size
MAX_HEADING_CHARS = 120
SHORT_LINE_SHARE = 0.6  # a line shorter than this share of its block ends a list-like line
MIN_OCR_SCORE = 0.5
TABLE_EDGE_SHARE = 0.3  # a continuing table ends/starts within this share of the page
MAX_HEADER_CELL_CHARS = 40
MIN_OCR_TABLE_ROWS = 3  # multi-cell OCR rows needed to call a run of rows a table
MAX_CONTINUATION_ROWS = 6  # single-cell rows allowed between two multi-cell rows of a table
OCR_COLUMN_TOLERANCE = 8.0  # points: a cell starting this far left of a column still belongs to it
OCR_CELL_GAP = 1.0  # a gap wider than this many line heights separates two cells on an OCR row
MAX_CAPTION_CHARS = 80

_DIGITS = re.compile(r"\d+")
_NUMBERED_CLAUSE = re.compile(r"^\d+(\.\d+)+\s")
_HEADER_PREFIXES = ("microsoft word - ",)


@dataclass(frozen=True)
class Element:
    """A piece of page content in reading order.

    Attributes:
        kind: "heading", "paragraph", "table" or "image_text".
        page: 1-based PDF page.
        text: Clean text; for a table, the Markdown of its rows on this page.
        top: Vertical position on the page, used for ordering.
        level: Heading level (1-3), 0 for other kinds.
        table_group: Group id of the table this element shows.
        source: "native" (text layer) or "ocr".
    """

    kind: str
    page: int
    text: str
    top: float
    level: int = 0
    table_group: str | None = None
    source: str = "native"


@dataclass(frozen=True)
class TableRow:
    pages: tuple[int, ...]  # more than one page when the row was split by a page break
    cells: tuple[str, ...]


@dataclass(frozen=True)
class Table:
    group_id: str
    title: str
    header: tuple[str, ...]
    header_generated: bool  # True when the source has no header row
    rows: tuple[TableRow, ...]

    @property
    def pages(self) -> tuple[int, ...]:
        return tuple(sorted({page for row in self.rows for page in row.pages}))


@dataclass
class DocumentContent:
    title: str
    page_count: int
    elements: dict[int, list[Element]]
    tables: list[Table] = field(default_factory=list)
    furniture_removed: int = 0

    def page_markdown(self, page: int) -> str:
        """Markdown of one page, anchored with an HTML comment."""
        parts = [f"<!-- page {page} -->"]
        for element in self.elements.get(page, []):
            if element.kind == "heading":
                parts.append("#" * element.level + " " + element.text)
            else:
                parts.append(element.text)
        return "\n\n".join(parts)

    def markdown(self) -> str:
        body = "\n\n".join(self.page_markdown(page) for page in range(1, self.page_count + 1))
        return f"# {self.title}\n\n{body}\n"

    def page_text(self, page: int) -> str:
        """Plain text of a page (table cells separated by ' | '), for checks and search tests."""
        return "\n".join(element.text for element in self.elements.get(page, []))


# ---------------------------------------------------------------- text cleaning


def clean_text(text: str) -> str:
    """Normalise extracted text for indexing.

    Compatibility forms are unified (NFKC: no-break spaces, ligatures). A soft
    hyphen left inside a line is a visible hyphen in these PDFs, so it becomes
    "-". Invisible format characters and icon-font glyphs are removed (the
    "strip" action of the safety checks). Spaces are collapsed line by line.
    """
    text = unicodedata.normalize("NFKC", text.replace(SOFT_HYPHEN, "-"))
    kept = "".join(char for char in text if unicodedata.category(char) not in {"Cf", "Co"})
    return "\n".join(" ".join(line.split()) for line in kept.splitlines()).strip()


def join_lines(lines: list[TextLine]) -> str:
    """Join the lines of a block into one paragraph.

    A trailing soft hyphen marks a hyphenated word: the halves are joined. A
    trailing "-" followed by a lower-case start is kept and joined. A line much
    shorter than the block's widest line ends a list-like line: a newline is kept.
    """
    widest = max(line.bbox[2] - line.bbox[0] for line in lines)
    text = lines[0].text
    for previous, line in zip(lines, lines[1:], strict=False):
        if text.endswith(SOFT_HYPHEN):
            text = text[:-1] + line.text
        elif text.endswith("-") and line.text[:1].islower():
            text += line.text
        elif _NUMBERED_CLAUSE.match(line.text) and text.rstrip().endswith((".", ":")):
            text += "\n" + line.text  # a new numbered clause ("7.3 ...") starts a new line
        elif previous.bbox[2] - previous.bbox[0] < SHORT_LINE_SHARE * widest:
            text += "\n" + line.text
        else:
            text += " " + line.text
    return text


# ---------------------------------------------------------------- page furniture


def furniture_key(text: str) -> str:
    """Comparison key for repeated margin lines: digits do not matter ("1/5" == "2/5")."""
    return _DIGITS.sub("#", " ".join(clean_text(text).lower().split()))


def repeated_margin_keys(
    pages: dict[int, list[tuple[str, Box]]], heights: dict[int, float]
) -> set[str]:
    """Keys of margin-zone lines that repeat on enough pages to be furniture."""
    counts: Counter[str] = Counter()
    for page, items in pages.items():
        height = heights[page]
        keys = {
            furniture_key(text)
            for text, box in items
            if box[1] < FURNITURE_ZONE * height or box[3] > (1 - FURNITURE_ZONE) * height
        }
        counts.update(keys)
    needed = max(2, FURNITURE_MIN_SHARE * len(pages))
    return {key for key, count in counts.items() if count >= needed}


def is_furniture(
    text: str, box: Box, height: float, repeated: set[str], *, band: bool = True
) -> bool:
    """Browser header/footer band, or a margin line repeated across pages.

    `band=False` for OCR text: the scans are screen captures without browser
    headers, and real content can sit at the very edge (a table row at 2 % of
    the page height on the recycling-centre scan).
    """
    if band and (box[1] < FURNITURE_BAND * height or box[3] > (1 - FURNITURE_BAND) * height):
        return True
    in_zone = box[1] < FURNITURE_ZONE * height or box[3] > (1 - FURNITURE_ZONE) * height
    return in_zone and furniture_key(text) in repeated


# ---------------------------------------------------------------- headings and paragraphs


def body_font_size(lines: list[TextLine]) -> float:
    """Most common font size, weighted by the amount of text."""
    sizes: Counter[float] = Counter()
    for line in lines:
        sizes[round(line.size * 2) / 2] += len(line.text)
    return sizes.most_common(1)[0][0] if sizes else 0.0


def heading_sizes(lines: list[TextLine], body: float) -> list[float]:
    """Distinct font sizes used for headings, largest first."""
    sizes = {
        round(line.size * 2) / 2
        for line in lines
        if line.size >= body + HEADING_SIZE_STEP and len(line.text) <= MAX_HEADING_CHARS
    }
    return sorted(sizes, reverse=True)


def heading_level(line: TextLine, alone: bool, body: float, sizes: list[float]) -> int:
    """Heading level 1-3 for a heading line, 0 for body text."""
    text = line.text.strip()
    if not text or len(text) > MAX_HEADING_CHARS:
        return 0
    rounded = round(line.size * 2) / 2
    if rounded in sizes:
        return min(sizes.index(rounded) + 1, 3)
    # A short bold line on its own, not ending like a sentence, is a minor heading.
    if line.bold and alone and not text.endswith((".", ",", ";", ":")):
        return min(len(sizes) + 1, 3)
    return 0


_LIST_START = re.compile(r"^\(?\d+[.)]\s|^[•●▪–*-]\s")


def continues_paragraph(previous_text: str, previous_box: Box, next_line: TextLine) -> bool:
    """True when a new block is the continuation of the previous paragraph.

    Word-exported PDFs often put each line of a paragraph in its own block. A
    continuation has no sentence end before it, starts less than half a line
    below, and does not start a numbered or bulleted item.
    """
    end = previous_text.rstrip()
    if not end or not (end[-1].isalpha() or end[-1] == ","):
        return False
    line_height = previous_box[3] - previous_box[1]
    gap = next_line.bbox[1] - previous_box[3]
    return -line_height < gap < 0.5 * line_height and not _LIST_START.match(next_line.text)


def native_elements(
    lines: list[TextLine], page: int, body: float, sizes: list[float]
) -> list[Element]:
    """Headings and paragraphs from the native text lines of one page, in block order."""
    elements: list[Element] = []
    blocks: list[list[TextLine]] = []
    for line in lines:
        if blocks and blocks[-1][-1].block == line.block:
            blocks[-1].append(line)
        else:
            blocks.append([line])

    last_line_box: Box | None = None  # last line of the paragraph just emitted
    for block in blocks:
        bold_lines = sum(line.bold for line in block)
        current: list[TextLine] = []
        for line in block:
            # A bold line is "alone" when it is the block's only line or its only bold line.
            alone = len(block) == 1 or (line.bold and bold_lines == 1)
            level = heading_level(line, alone=alone, body=body, sizes=sizes)
            if level:
                last_line_box = _emit_paragraph(elements, current, page, last_line_box)
                current = []
                last_line_box = None  # never join a paragraph across a heading
                elements.append(
                    Element("heading", page, clean_text(line.text), line.bbox[1], level)
                )
            else:
                current.append(line)
        last_line_box = _emit_paragraph(elements, current, page, last_line_box)
    return elements


def _emit_paragraph(
    elements: list[Element], lines: list[TextLine], page: int, last_line_box: Box | None
) -> Box | None:
    """Append the lines as a paragraph, or extend the previous paragraph when they continue it.

    Returns the box of the last line written, used to detect the next continuation.
    """
    if not lines:
        return last_line_box
    text = clean_text(join_lines(lines))
    previous = elements[-1] if elements else None
    if (
        text
        and previous is not None
        and previous.kind == "paragraph"
        and last_line_box is not None
        and continues_paragraph(previous.text, last_line_box, lines[0])
    ):
        elements[-1] = replace(previous, text=previous.text + " " + text)
    elif text:
        elements.append(Element("paragraph", page, text, lines[0].bbox[1]))
    return lines[-1].bbox


# ---------------------------------------------------------------- OCR text


def _centre_inside(box: Box, areas: list[Box]) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(area[0] <= x <= area[2] and area[1] <= y <= area[3] for area in areas)


@dataclass(frozen=True)
class OcrCell:
    """Text recognised on one row, between two wide gaps."""

    box: Box
    text: str


def _union(boxes: list[Box]) -> Box:
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def ocr_cell_rows(lines: list[OcrLine]) -> list[list[OcrCell]]:
    """Group OCR lines into visual rows, split at wide gaps (more than 1.5 line heights) into cells."""
    rows: list[list[OcrLine]] = []
    for line in sorted(lines, key=lambda item: ((item.bbox[1] + item.bbox[3]) / 2, item.bbox[0])):
        if rows and vertical_overlap(rows[-1][0].bbox, line.bbox) >= 0.5:
            rows[-1].append(line)
        else:
            rows.append([line])
    result = []
    for row in rows:
        row.sort(key=lambda item: item.bbox[0])
        height = max(item.bbox[3] - item.bbox[1] for item in row)
        cells: list[list[OcrLine]] = [[row[0]]]
        for previous, item in zip(row, row[1:], strict=False):
            if item.bbox[0] - previous.bbox[2] > OCR_CELL_GAP * height:
                cells.append([item])
            else:
                cells[-1].append(item)
        result.append(
            [
                OcrCell(
                    _union([item.bbox for item in cell]),
                    " ".join(item.text.strip() for item in cell),
                )
                for cell in cells
            ]
        )
    return result


def row_box(cells: list[OcrCell]) -> Box:
    return _union([cell.box for cell in cells])


def row_text(cells: list[OcrCell]) -> str:
    """A row as text; cells separated by " | " so column breaks stay visible."""
    return " | ".join(cell.text for cell in cells)


def ocr_rows(lines: list[OcrLine]) -> list[tuple[Box, str]]:
    """Visual rows as (box, text), with " | " at column breaks."""
    return [(row_box(cells), row_text(cells)) for cells in ocr_cell_rows(lines)]


# "(", bullet, hyphen, en dash, asterisk: a line starting like this continues a cell.
_CONTINUATION_STARTS = ("(", chr(0x2022), "-", chr(0x2013), "*")


def _starts_as_continuation(text: str) -> bool:
    return not text or text[:1].islower() or text.startswith(_CONTINUATION_STARTS)


def find_ocr_tables(rows: list[list[OcrCell]]) -> list[tuple[int, int]]:
    """Index ranges of rows that form a table in OCR text.

    A table is a run of at least MIN_OCR_TABLE_ROWS multi-cell rows, close to
    each other (gap under 2.5 row heights), with at most MAX_CONTINUATION_ROWS
    single-cell rows between them (cells continued on the next line).
    Continuation rows right after the last multi-cell row are included too.
    """
    ranges: list[tuple[int, int]] = []
    start = last = -1
    count = 0
    for index, row in enumerate(rows):
        if len(row) < 2:
            continue
        previous_box = row_box(rows[index - 1]) if index else None
        close = (
            last >= 0
            and index - last - 1 <= MAX_CONTINUATION_ROWS
            and previous_box is not None
            and row_box(row)[1] - previous_box[3] < 2.5 * (previous_box[3] - previous_box[1])
        )
        if close:
            last = index
            count += 1
            continue
        if count >= MIN_OCR_TABLE_ROWS:
            ranges.append((start, last))
        start = last = index
        count = 1
    if count >= MIN_OCR_TABLE_ROWS:
        ranges.append((start, last))

    extended = []
    for first, end in ranges:
        while end + 1 < len(rows) and _starts_as_continuation(rows[end + 1][0].text):
            gap = row_box(rows[end + 1])[1] - row_box(rows[end])[3]
            if gap >= 1.5 * (row_box(rows[end])[3] - row_box(rows[end])[1]):
                break
            end += 1
        extended.append((first, end))
    return extended


def ocr_table(rows: list[list[OcrCell]]) -> RawTable:
    """Rebuild a table from OCR rows: the widest row fixes the columns; a row whose first
    column is empty or starts like a continuation adds its cells to the row above."""
    columns = [cell.box for cell in max(rows, key=len)]
    starts = [box[0] for box in columns]

    def column_of(cell: OcrCell) -> int:
        """The column whose span overlaps the cell most; centred header words start left
        of their column, so the start position alone is not enough."""
        spans = [
            (start, starts[index + 1] if index + 1 < len(starts) else float("inf"))
            for index, start in enumerate(starts)
        ]
        overlaps = [
            min(cell.box[2], right) - max(cell.box[0] - OCR_COLUMN_TOLERANCE, left)
            for left, right in spans
        ]
        return max(range(len(spans)), key=lambda index: overlaps[index])

    logical: list[list[str]] = []
    for row in rows:
        by_column: dict[int, str] = {}
        for cell in row:
            column = column_of(cell)
            by_column[column] = f"{by_column.get(column, '')} {cell.text}".strip()
        first = by_column.get(0, "")
        if logical and _starts_as_continuation(first):
            for column, text in by_column.items():
                logical[-1][column] = f"{logical[-1][column]} {text}".strip()
        else:
            logical.append([by_column.get(column, "") for column in range(len(starts))])
    box = _union([row_box(row) for row in rows])
    return RawTable(box, tuple(tuple(clean_text(cell) for cell in row) for row in logical))


def ocr_elements(rows: list[tuple[Box, str]], page: int, kind: str) -> list[Element]:
    """Paragraphs from OCR rows: rows closer than their own height belong together."""
    elements: list[Element] = []
    group: list[tuple[Box, str]] = []

    def flush() -> None:
        if group:
            text = clean_text("\n".join(text for _, text in group))
            if text:
                elements.append(Element(kind, page, text, group[0][0][1], source="ocr"))
            group.clear()

    for box, text in rows:
        if group:
            previous = group[-1][0]
            if box[1] - previous[3] > 0.8 * (previous[3] - previous[1]):
                flush()
        group.append((box, text))
    flush()
    return elements


# ---------------------------------------------------------------- tables


def looks_like_header(row: tuple[str, ...]) -> bool:
    """A header row: every cell filled, short, and without figures."""
    return bool(row) and all(
        cell and len(cell) <= MAX_HEADER_CELL_CHARS and not any(char.isdigit() for char in cell)
        for cell in row
    )


def merge_continuation_rows(rows: list[TableRow]) -> list[TableRow]:
    """Merge rows that continue the previous one (a cell split by a page or line break).

    A row continues the previous one when it leaves a cell empty and its first
    cell is empty or starts like a continuation ("(" or a lower-case letter).
    """
    merged: list[TableRow] = []
    for row in rows:
        first = row.cells[0] if row.cells else ""
        continues = (
            merged
            and any(not cell for cell in row.cells)
            and (not first or first.startswith("(") or first[:1].islower())
        )
        if continues:
            previous = merged[-1]
            cells = tuple(
                " ".join(part for part in (old, new) if part)
                for old, new in zip(previous.cells, row.cells, strict=False)
            )
            pages = tuple(sorted(set(previous.pages) | set(row.pages)))
            merged[-1] = TableRow(pages, cells)
        else:
            merged.append(row)
    return merged


def _normalised_row(row: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(" ".join(cell.lower().split()) for cell in row)


def group_tables(
    page_tables: dict[int, list[RawTable]], heights: dict[int, float]
) -> list[tuple[str, list[tuple[int, RawTable]]]]:
    """Group tables across pages: a table starting at the top of a page with the same
    number of columns as the table ending at the bottom of the previous page continues it."""
    groups: list[tuple[str, list[tuple[int, RawTable]]]] = []
    previous: tuple[int, RawTable] | None = None
    for page in sorted(page_tables):
        for index, table in enumerate(page_tables[page]):
            continues = (
                previous is not None
                and index == 0
                and previous[0] == page - 1
                and previous[1].column_count == table.column_count
                and previous[1].bbox[3] > (1 - TABLE_EDGE_SHARE) * heights[previous[0]]
                and table.bbox[1] < TABLE_EDGE_SHARE * heights[page]
            )
            if continues:
                groups[-1][1].append((page, table))
            else:
                groups.append((f"p{page}.table{index + 1}", [(page, table)]))
            previous = (page, table)
    return groups


def build_table(group_id: str, parts: list[tuple[int, RawTable]], title: str) -> Table:
    """Header policy, repeated-header removal and row merging for one table group."""
    first_row = parts[0][1].rows[0]
    header_generated = not looks_like_header(first_row)
    header = (
        tuple(f"Column {number}" for number in range(1, len(first_row) + 1))
        if header_generated
        else first_row
    )
    rows: list[TableRow] = []
    for position, (page, table) in enumerate(parts):
        table_rows = list(table.rows)
        if (
            not header_generated
            and table_rows
            and _normalised_row(table_rows[0]) == _normalised_row(header)
        ):
            table_rows = table_rows[1:]  # the header printed again on every page
        elif position == 0 and not header_generated:
            table_rows = table_rows[1:]
        rows.extend(
            TableRow((page,), tuple(clean_text(cell) for cell in row)) for row in table_rows
        )
    return Table(
        group_id,
        title,
        tuple(clean_text(cell) for cell in header),
        header_generated,
        tuple(merge_continuation_rows(rows)),
    )


def table_markdown(header: tuple[str, ...], rows: list[TableRow]) -> str:
    """A Markdown table; pipes inside cells are escaped."""

    def line(cells: tuple[str, ...]) -> str:
        return (
            "| " + " | ".join(cell.replace("|", "\\|").replace("\n", " ") for cell in cells) + " |"
        )

    return "\n".join(
        [
            line(header),
            "| " + " | ".join("---" for _ in header) + " |",
            *(line(row.cells) for row in rows),
        ]
    )


# ---------------------------------------------------------------- document


def document_title(title_hint: str, elements: dict[int, list[Element]], fallback: str) -> str:
    """The PDF metadata title when meaningful, else the first top-level heading, else the fallback."""
    hint = title_hint.strip()
    for prefix in _HEADER_PREFIXES:
        if hint.lower().startswith(prefix):
            hint = hint[len(prefix) :]
    if (
        hint
        and hint.lower() not in {"untitled", "document"}
        and not hint.lower().endswith((".pdf", ".doc", ".docx"))
    ):
        return clean_text(hint)
    headings = [e for page in sorted(elements) for e in elements[page] if e.kind == "heading"]
    if headings:
        return min(headings, key=lambda element: (element.level, element.page, element.top)).text
    return fallback


def _table_title(elements: dict[int, list[Element]], page: int, top: float) -> str:
    """The heading above a table; on a page without headings (a scan), a short caption line above it."""
    above = [
        e for e in elements.get(page, []) if e.top < top and e.kind in ("heading", "paragraph")
    ]
    for element in reversed(above):
        if element.kind == "heading":
            return element.text
        is_caption = (
            "\n" not in element.text
            and len(element.text) <= MAX_CAPTION_CHARS
            and not element.text.rstrip().endswith((".", "!", "?"))  # a caption, not a sentence
        )
        if is_caption:
            return element.text
    earlier = [e for p in range(1, page) for e in elements.get(p, []) if e.kind == "heading"]
    return earlier[-1].text if earlier else ""


@dataclass(frozen=True)
class PageInput:
    """What the structure stage needs from one audited page."""

    page: int
    kind: str  # native, mixed, scanned or empty
    height: float
    lines: list[TextLine]
    tables: list[RawTable]
    ocr_lines: list[OcrLine] | None
    image_boxes: list[Box]
    excluded_ocr_boxes: list[Box]


def build_content(pages: list[PageInput], title_hint: str, fallback_title: str) -> DocumentContent:
    """Turn audited pages into ordered, cleaned elements and grouped tables."""
    heights = {page.page: page.height for page in pages}

    # OCR text that counts as content: the whole page when scanned, the image areas when mixed.
    ocr_by_page: dict[int, list[OcrLine]] = {}
    for page in pages:
        if not page.ocr_lines or page.kind not in ("scanned", "mixed"):
            continue
        usable = [
            line
            for line in page.ocr_lines
            if line.score >= MIN_OCR_SCORE
            and line.text.strip()
            and not _centre_inside(line.bbox, page.excluded_ocr_boxes)
            and (page.kind == "scanned" or _centre_inside(line.bbox, page.image_boxes))
        ]
        ocr_by_page[page.page] = usable

    margin_items = {
        page.page: [(line.text, line.bbox) for line in page.lines]
        + [(line.text, line.bbox) for line in ocr_by_page.get(page.page, [])]
        for page in pages
    }
    repeated = repeated_margin_keys(margin_items, heights)
    removed = 0
    kept_lines: dict[int, list[TextLine]] = {}
    kept_ocr: dict[int, list[OcrLine]] = {}
    for page in pages:
        kept_lines[page.page] = [
            line
            for line in page.lines
            if not is_furniture(line.text, line.bbox, page.height, repeated)
        ]
        kept_ocr[page.page] = [
            line
            for line in ocr_by_page.get(page.page, [])
            if not is_furniture(line.text, line.bbox, page.height, repeated, band=False)
        ]
        removed += len(page.lines) - len(kept_lines[page.page])
        removed += len(ocr_by_page.get(page.page, [])) - len(kept_ocr[page.page])

    all_lines = [line for lines in kept_lines.values() for line in lines]
    body = body_font_size(all_lines)
    sizes = heading_sizes(all_lines, body)

    elements: dict[int, list[Element]] = {}
    page_tables: dict[int, list[RawTable]] = {page.page: list(page.tables) for page in pages}
    for page in pages:
        flow = native_elements(kept_lines[page.page], page.page, body, sizes)
        if kept_ocr[page.page]:
            cell_rows = ocr_cell_rows(kept_ocr[page.page])
            table_rows: set[int] = set()
            if page.kind == "scanned":  # tables are rebuilt only from full-page scans
                for first, last in find_ocr_tables(cell_rows):
                    page_tables[page.page].append(ocr_table(cell_rows[first : last + 1]))
                    table_rows.update(range(first, last + 1))
            text_rows = [
                (row_box(cells), row_text(cells))
                for index, cells in enumerate(cell_rows)
                if index not in table_rows
            ]
            kind = "paragraph" if page.kind == "scanned" else "image_text"
            flow += ocr_elements(text_rows, page.page, kind)
        elements[page.page] = sorted(flow, key=lambda element: element.top)

    tables: list[Table] = []
    page_tables = {page: found for page, found in page_tables.items() if found}
    for group_id, parts in group_tables(page_tables, heights):
        first_page, first_table = parts[0]
        table = build_table(
            group_id, parts, _table_title(elements, first_page, first_table.bbox[1])
        )
        tables.append(table)
        for page, raw in parts:
            page_rows = [row for row in table.rows if row.pages[0] == page]
            if page_rows:
                text = table_markdown(table.header, page_rows)
                elements[page].append(
                    Element("table", page, text, raw.bbox[1], table_group=group_id)
                )
        for page, _ in parts:
            elements[page].sort(key=lambda element: element.top)

    title = document_title(title_hint, elements, fallback_title)
    return DocumentContent(title, len(pages), elements, tables, removed)
