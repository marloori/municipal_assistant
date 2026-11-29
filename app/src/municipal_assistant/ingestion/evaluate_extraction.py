"""Extraction evaluation against the Workshop 5 references (Step 2a checkpoint).

The references were checked by hand by the course, for these 12 PDFs only:
- quality_evidence.json: 20 cases of facts that must survive extraction, as
  text terms or as table rows (label, cells, header);
- table_annotations.json: columns and rows of the 7 table groups.

They measure the pipeline; the pipeline never reads them (unseen PDFs come
without annotations).

Usage:
    uv run python -m municipal_assistant.ingestion.evaluate_extraction data/corpus \\
        --references fusion_code/FAI_Academy_workshop_5_solution/data/latentia
"""

import argparse
import json
import logging
import re
import sys
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from municipal_assistant.ingestion.extraction import DocumentContent, Table
from municipal_assistant.ingestion.ocr import DEFAULT_MODEL_DIR, RapidOcrEngine
from municipal_assistant.ingestion.pipeline import ExtractionResult, extract_pdf

logger = logging.getLogger(__name__)

# Typographic variants that OCR and PDF generators mix freely.
_EQUIVALENTS = {code: "-" for code in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2212)} | {
    0x2018: "'",
    0x2019: "'",
    0x201C: '"',
    0x201D: '"',
}


def normalise(text: str) -> str:
    """Lower-case NFKC text with unified dashes and quotes and collapsed whitespace."""
    text = unicodedata.normalize("NFKC", text).translate(_EQUIVALENTS).lower()
    return " ".join(text.split())


def compact(text: str) -> str:
    """normalise() without any whitespace: tolerates OCR spacing differences."""
    return re.sub(r"\s+", "", normalise(text))


def find_term(haystack: str, needle: str) -> str | None:
    """'exact' when the term is present, 'spacing' when present ignoring spaces, else None."""
    if normalise(needle) in normalise(haystack):
        return "exact"
    if compact(needle) in compact(haystack):
        return "spacing"
    return None


@dataclass
class AssertionResult:
    passed: bool
    mode: str  # "exact", "spacing", "relaxed" or "missing"
    detail: str = ""


@dataclass
class CaseResult:
    case_id: str
    file_name: str
    pages: list[int]
    assertions: list[AssertionResult] = field(default_factory=list)

    @property
    def status(self) -> str:
        if not all(result.passed for result in self.assertions):
            return "fail"
        if all(result.mode == "exact" for result in self.assertions):
            return "pass"
        return "pass (tolerant)"


def _cell(row_cells: tuple[str, ...], index: str) -> str:
    position = int(index)
    return row_cells[position] if position < len(row_cells) else ""


def _row_matches(cells: tuple[str, ...], assertion: dict) -> bool:
    joined = " | ".join(cells)
    label = assertion.get("row_label")
    if label and not (cells and find_term(cells[0], label)):
        return False
    if not all(find_term(joined, term) for term in assertion.get("terms", [])):
        return False
    for index, terms in assertion.get("cell_terms", {}).items():
        if not all(find_term(_cell(cells, index), term) for term in terms):
            return False
    return all(
        normalise(_cell(cells, index)) == normalise(value)
        for index, value in assertion.get("exact_cells", {}).items()
    )


def check_table_row(
    assertion: dict, tables: list[Table], pages: list[int], page_text: str
) -> AssertionResult:
    """Strict: a row of an extracted table matches label, cells and header.
    Relaxed: the same strings appear together on one text line (OCR without table structure)."""
    headers = assertion.get("headers")
    for table in tables:
        if not set(table.pages) & set(pages):
            continue
        if headers and [normalise(h) for h in table.header] != [normalise(h) for h in headers]:
            continue
        for row in table.rows:
            if _row_matches(row.cells, assertion):
                return AssertionResult(
                    True, "exact", f"row in table '{table.title or table.group_id}'"
                )
    expected = [assertion.get("row_label") or ""] + list(assertion.get("terms", []))
    expected += [term for terms in assertion.get("cell_terms", {}).values() for term in terms]
    expected += [value for value in assertion.get("exact_cells", {}).values() if value]
    expected = [term for term in expected if term]
    for line in page_text.splitlines():
        if expected and all(find_term(line, term) for term in expected):
            return AssertionResult(True, "relaxed", "strings on one line, no table structure")
    return AssertionResult(False, "missing", f"row not found: {expected}")


def check_case(case: dict, file_name: str, content: DocumentContent) -> CaseResult:
    pages = case["page_numbers"]
    text = "\n".join(content.page_text(page) for page in pages)
    result = CaseResult(case["case_id"], file_name, pages)
    for assertion in case["assertions"]:
        if assertion["kind"] == "text":
            modes = {term: find_term(text, term) for term in assertion["terms"]}
            missing = [term for term, mode in modes.items() if mode is None]
            if missing:
                result.assertions.append(AssertionResult(False, "missing", f"missing: {missing}"))
            else:
                mode = "exact" if all(m == "exact" for m in modes.values()) else "spacing"
                result.assertions.append(AssertionResult(True, mode))
        elif assertion["kind"] == "table_row":
            result.assertions.append(check_table_row(assertion, content.tables, pages, text))
        else:
            result.assertions.append(
                AssertionResult(False, "missing", f"unknown kind {assertion['kind']}")
            )
    return result


def _cell_md(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_report(
    results: dict[str, ExtractionResult],
    cases: list[CaseResult],
    table_refs: list[dict],
    sha_to_file: dict[str, str],
    command: str,
) -> str:
    statuses = Counter(case.status for case in cases)
    lines = [
        "# Extraction evaluation (Step 2a)",
        "",
        f"Generated on {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by:",
        "",
        f"    {command}",
        "",
        "References: Workshop 5 `quality_evidence.json` and `table_annotations.json`, checked by hand for "
        "these PDFs. The pipeline never reads them. Do not edit by hand: rerun the command.",
        "",
        "## Summary",
        "",
        f"- Evidence cases: {len(cases)} (pass {statuses['pass']}, pass with tolerance "
        f"{statuses['pass (tolerant)']}, fail {statuses['fail']}).",
        "  Tolerance means a term matched only ignoring spaces, or a table row was found as text on "
        "one line without table structure.",
        f"- Documents: {len(results)}; pages: {sum(r.audit.page_count for r in results.values())}; "
        f"furniture lines removed: {sum(r.content.furniture_removed for r in results.values() if r.content)}.",
        "",
        "## Evidence cases",
        "",
        "| Case | Document | Pages | Result | Notes |",
        "| --- | --- | --- | --- | --- |",
    ]
    for case in cases:
        notes = "; ".join(f"{a.mode}: {a.detail}" if a.detail else a.mode for a in case.assertions)
        lines.append(
            f"| {case.case_id} | {_cell_md(case.file_name)} | {case.pages} | {case.status} | {_cell_md(notes)} |"
        )

    lines += [
        "",
        "## Tables",
        "",
        "Expected rows come from the Workshop 5 annotations; found rows are the raw rows PyMuPDF detected "
        "on that page (before header removal and row merging). Tables inside scanned images have no "
        "native table: their rows are only OCR text (see the evidence cases and Step 2b).",
        "",
        "| Document | Page | Reference | Expected (cols x rows) | Found (cols x rows) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for ref in table_refs:
        file_name = sha_to_file.get(ref["source_sha256"], "?")
        result = results.get(file_name)
        found = "-"
        if result is not None:
            page = next(
                (p for p in result.audit.pages if p.inventory.page == ref["page_number"]), None
            )
            if page is not None and page.data is not None:
                if page.data.tables:
                    found = ", ".join(f"{t.column_count} x {len(t.rows)}" for t in page.data.tables)
                elif page.inventory.kind == "scanned":
                    found = "scanned: OCR text only"
        lines.append(
            f"| {_cell_md(file_name)} | {ref['page_number']} | {_cell_md(ref.get('title', ''))} "
            f"| {ref['expected_columns']} x {ref['expected_rows']} | {found} |"
        )

    lines += [
        "",
        "## Documents",
        "",
        "| Document | Title | Pages | Headings | Paragraphs | Tables | Image text | Furniture removed | Seconds |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for file_name, result in results.items():
        if result.content is None:
            lines.append(
                f"| {_cell_md(file_name)} | rejected | | | | | | | {result.audit.seconds:.1f} |"
            )
            continue
        kinds = Counter(e.kind for page in result.content.elements.values() for e in page)
        lines.append(
            f"| {_cell_md(file_name)} | {_cell_md(result.content.title)} | {result.content.page_count} "
            f"| {kinds['heading']} | {kinds['paragraph']} | {len(result.content.tables)} "
            f"| {kinds['image_text']} | {result.content.furniture_removed} | {result.audit.seconds:.1f} |"
        )
    lines.append("")
    return "\n".join(lines)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate extraction against the Workshop 5 references."
    )
    parser.add_argument("corpus", type=Path)
    parser.add_argument(
        "--references", type=Path, required=True, help="Workshop 5 data/latentia folder"
    )
    parser.add_argument("--report", type=Path, default=Path("docs/extraction-eval.md"))
    parser.add_argument("--dump-dir", type=Path, default=Path("output/extraction"))
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    ocr = None if args.no_ocr else RapidOcrEngine(args.model_dir)
    results: dict[str, ExtractionResult] = {}
    args.dump_dir.mkdir(parents=True, exist_ok=True)
    for path in sorted(args.corpus.glob("*.pdf")):
        started = time.perf_counter()
        result = extract_pdf(path.read_bytes(), path.name, ocr)
        results[path.name] = result
        if result.content is not None:
            dump = args.dump_dir / f"{result.audit.sha256[:12]}-{_slug(path.stem)}.md"
            dump.write_text(result.content.markdown(), encoding="utf-8", newline="\n")
        logger.info("%-60s %5.1fs", path.name, time.perf_counter() - started)

    sha_to_file = {result.audit.sha256: name for name, result in results.items()}
    evidence = json.loads((args.references / "quality_evidence.json").read_text(encoding="utf-8"))
    table_refs = json.loads(
        (args.references / "table_annotations.json").read_text(encoding="utf-8")
    )
    cases = []
    for case in evidence["cases"]:
        file_name = sha_to_file.get(case["source_sha256"])
        result = results.get(file_name) if file_name else None
        if result is None or result.content is None:
            missing = CaseResult(case["case_id"], file_name or "?", case["page_numbers"])
            missing.assertions.append(AssertionResult(False, "missing", "document not extracted"))
            cases.append(missing)
            continue
        cases.append(check_case(case, file_name or "?", result.content))

    command = "uv run python -m municipal_assistant.ingestion.evaluate_extraction " + " ".join(
        argv if argv is not None else sys.argv[1:]
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        render_report(results, cases, table_refs["annotations"], sha_to_file, command),
        encoding="utf-8",
        newline="\n",
    )
    failed = [case.case_id for case in cases if case.status == "fail"]
    logger.info(
        "Evidence: %d/%d passed. Report: %s", len(cases) - len(failed), len(cases), args.report
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
