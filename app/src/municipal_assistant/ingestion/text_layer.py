"""Text spans of a PDF page, with the rendering attributes the safety checks need.

PyMuPDF's `get_texttrace()` reports, for every run of text, the attributes that
decide whether a person can see it: render mode, opacity, colour, size and the
optional-content layer. `get_text()` drops these, which is why it is not used here.
"""

from dataclasses import dataclass

import pymupdf

# PDF text render mode 3 draws nothing: the text exists only for extraction.
INVISIBLE_RENDER_TYPE = 3
REPLACEMENT_CHARACTER = "\ufffd"

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class TextSpan:
    """A run of text with uniform rendering attributes.

    Attributes:
        index: Position in the page's span list; used to quarantine spans.
        text: The characters, as an extractor would read them.
        bbox: Bounding box in PDF points (x0, y0, x1, y1).
        font_size: Font size in points.
        colour: Fill colour as RGB in 0..1.
        opacity: Fill opacity in 0..1.
        render_type: 0 fill, 1 stroke, 2 fill and stroke, 3 invisible.
        layer: Name of the optional-content layer, if any.
    """

    index: int
    text: str
    bbox: Box
    font_size: float
    colour: tuple[float, float, float]
    opacity: float
    render_type: int
    layer: str | None

    @property
    def is_invisible_mode(self) -> bool:
        return self.render_type == INVISIBLE_RENDER_TYPE


def pdf_page_number(page: pymupdf.Page) -> int:
    """1-based number of a page loaded from a document (PyMuPDF types it as optional)."""
    if page.number is None:
        raise ValueError("The page is not attached to a document.")
    return page.number + 1


def to_rgb(colorspace: int, colour: tuple | list | None) -> tuple[float, float, float]:
    """Convert a PDF colour (grey, RGB or CMYK) to RGB in 0..1.

    An unknown colour space is treated as black: the colour check then sees
    "visible ink" and stays silent, and the OCR comparison still applies.
    """
    values = tuple(float(value) for value in (colour or ()))
    if colorspace == 1 and values:
        return (values[0], values[0], values[0])
    if colorspace == 4 and len(values) >= 4:
        cyan, magenta, yellow, black = values[:4]
        return ((1 - cyan) * (1 - black), (1 - magenta) * (1 - black), (1 - yellow) * (1 - black))
    if len(values) >= 3:
        return (values[0], values[1], values[2])
    return (0.0, 0.0, 0.0)


def _box(values: tuple | list) -> Box:
    return (float(values[0]), float(values[1]), float(values[2]), float(values[3]))


def line_runs(chars: list, font_size: float) -> list[list]:
    """Split the characters of one trace run where a new line starts.

    A trace run holds consecutive characters with the same attributes, and some PDF
    producers write a whole paragraph, or several, as one run. Its box then covers all
    those lines, and quarantining it would drop every line inside the box (D-041). A new
    line starts where the baseline moves by more than half the font size; superscripts
    and subscripts move less and stay on their line.
    """
    runs: list[list] = []
    baseline: float | None = None
    for char in chars:
        y = float(char[2][1])  # the glyph's origin: (x, y) of its baseline
        if baseline is None or abs(y - baseline) > 0.5 * max(font_size, 1.0):
            runs.append([])
        runs[-1].append(char)
        baseline = y
    return runs


def extract_spans(page: pymupdf.Page) -> list[TextSpan]:
    """Return the page's non-blank text spans in content-stream order, one line at most each."""
    spans: list[TextSpan] = []
    for raw in page.get_texttrace():
        font_size = float(raw["size"])
        runs = line_runs(raw["chars"], font_size)
        for chars in runs:
            # A negative code point means the glyph has no Unicode mapping.
            text = "".join(
                chr(char[0]) if char[0] >= 0 else REPLACEMENT_CHARACTER for char in chars
            )
            if not text.strip():
                continue
            if len(runs) == 1:
                box = _box(raw["bbox"])
            else:
                box = union_box([_box(char[3]) for char in chars])
            spans.append(
                TextSpan(
                    index=len(spans),
                    text=text,
                    bbox=box,
                    font_size=font_size,
                    colour=to_rgb(raw["colorspace"], raw["color"]),
                    opacity=float(raw.get("opacity", 1.0)),
                    render_type=int(raw["type"]),
                    layer=raw.get("layer") or None,
                )
            )
    return spans


def union_box(boxes: list[Box]) -> Box:
    """Smallest box containing all the given boxes."""
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def vertical_overlap(first: Box, second: Box) -> float:
    """Shared height of two boxes, as a share of the shorter one (0..1)."""
    shared = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
    shorter = min(first[3] - first[1], second[3] - second[1])
    return shared / shorter if shorter > 0 else 0.0


def group_lines(spans: list[TextSpan]) -> list[list[TextSpan]]:
    """Group consecutive spans that sit on the same visual line (vertical overlap >= 50%)."""
    groups: list[list[TextSpan]] = []
    for span in spans:
        if groups and vertical_overlap(union_box([s.bbox for s in groups[-1]]), span.bbox) >= 0.5:
            groups[-1].append(span)
        else:
            groups.append([span])
    return groups
