"""The retrieval golden set: loading and validation.

The set (tests/eval/retrieval/v<N>/golden.json) is written by hand from the
corpus. Each query lists evidence items; each item lists the places where it
can be found as (document, page, terms). Labels name the evidence, not chunk
ids: chunk ids change whenever chunking changes, and the evaluation must
compare chunking and retrieval variants on the same labels.

Documents are referred to by an alias mapped to a corpus file name; the
document id is computed from the file's bytes exactly as ingestion does, so a
label can never point at a different version of a file.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from municipal_assistant.ingestion.pipeline import document_id_for

GROUPS = ("client", "paraphrase", "follow_up", "unanswerable", "canary")


class GoldenSetError(ValueError):
    """The golden set file is inconsistent; the message lists every problem."""


@dataclass(frozen=True)
class Source:
    """One place where an evidence item can be read."""

    document: str  # alias in the golden file
    file: str
    document_id: str
    page: int  # 1-based PDF page
    terms: tuple[str, ...]


@dataclass(frozen=True)
class Evidence:
    """A fact an answer needs; found when any one of its sources is retrieved."""

    evidence_id: str
    what: str
    sources: tuple[Source, ...]


@dataclass(frozen=True)
class GoldenQuery:
    query_id: str
    group: str
    text: str
    evidence: tuple[Evidence, ...]
    max_rank: int | None = None  # canaries: every evidence item at or above this rank
    note: str = ""

    @property
    def answerable(self) -> bool:
        return bool(self.evidence)


@dataclass(frozen=True)
class GoldenSet:
    name: str
    version: int
    status: str
    matching: str
    evidence: dict[str, Evidence]
    queries: tuple[GoldenQuery, ...]


def _file_facts(corpus_dir: Path, file_name: str) -> tuple[str, int]:
    """(document id, page count) of a corpus file."""
    data = (corpus_dir / file_name).read_bytes()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        pages = document.page_count
    return document_id_for(hashlib.sha256(data).hexdigest()), pages


def _load_documents(raw: dict, corpus_dir: Path, problems: list[str]) -> dict[str, tuple]:
    documents = {}
    for alias, file_name in raw.get("documents", {}).items():
        if Path(file_name).name != file_name or not (corpus_dir / file_name).is_file():
            problems.append(f"document {alias!r}: file {file_name!r} not found in {corpus_dir}")
            continue
        documents[alias] = (file_name, *_file_facts(corpus_dir, file_name))
    return documents


def _load_evidence(raw: dict, documents: dict, problems: list[str]) -> dict[str, Evidence]:
    evidence = {}
    for evidence_id, item in raw.get("evidence", {}).items():
        sources = []
        for source in item.get("sources", []):
            alias, page, terms = source.get("document"), source.get("page"), source.get("terms")
            if alias not in documents:
                problems.append(f"evidence {evidence_id!r}: unknown document {alias!r}")
                continue
            file_name, document_id, page_count = documents[alias]
            if not isinstance(page, int) or not 1 <= page <= page_count:
                problems.append(
                    f"evidence {evidence_id!r}: page {page!r} outside 1..{page_count} of {alias!r}"
                )
                continue
            if not terms or not all(isinstance(term, str) and term.strip() for term in terms):
                problems.append(f"evidence {evidence_id!r}: every source needs non-empty terms")
                continue
            sources.append(Source(alias, file_name, document_id, page, tuple(terms)))
        if not sources:
            problems.append(f"evidence {evidence_id!r}: no valid source")
            continue
        evidence[evidence_id] = Evidence(evidence_id, item.get("what", ""), tuple(sources))
    return evidence


def _load_query(item: dict, evidence: dict[str, Evidence], problems: list[str]) -> GoldenQuery:
    query_id = item.get("id", "?")
    group = item.get("group")
    if group not in GROUPS:
        problems.append(f"query {query_id}: unknown group {group!r}")
    if not str(item.get("query", "")).strip():
        problems.append(f"query {query_id}: empty query text")
    evidence_ids = item.get("evidence", [])
    unknown = [evidence_id for evidence_id in evidence_ids if evidence_id not in evidence]
    if unknown:
        problems.append(f"query {query_id}: unknown evidence {unknown}")
    if group == "unanswerable" and evidence_ids:
        problems.append(f"query {query_id}: an unanswerable query cannot list evidence")
    if not evidence_ids and not item.get("note"):
        problems.append(f"query {query_id}: a query without evidence needs a note saying why")
    max_rank = item.get("max_rank")
    if group == "canary" and (not isinstance(max_rank, int) or max_rank < 1 or not evidence_ids):
        problems.append(f"query {query_id}: a canary needs evidence and max_rank >= 1")
    return GoldenQuery(
        query_id=query_id,
        group=group or "",
        text=str(item.get("query", "")),
        evidence=tuple(evidence[e] for e in evidence_ids if e in evidence),
        max_rank=max_rank,
        note=item.get("note", ""),
    )


def load_golden(path: Path, corpus_dir: Path) -> GoldenSet:
    """Load and validate a golden set against the corpus files.

    Raises:
        GoldenSetError: listing every problem found (unknown references,
            missing files, pages outside the PDF, duplicate ids, unused
            evidence), so a broken label is never silently skipped.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    documents = _load_documents(raw, corpus_dir, problems)
    evidence = _load_evidence(raw, documents, problems)
    queries = tuple(_load_query(item, evidence, problems) for item in raw.get("queries", []))

    seen: set[str] = set()
    for query in queries:
        if query.query_id in seen:
            problems.append(f"query {query.query_id}: duplicate id")
        seen.add(query.query_id)
    used = {item.evidence_id for query in queries for item in query.evidence}
    unused = sorted(set(evidence) - used)
    if unused:
        problems.append(f"evidence never used by a query: {unused}")
    if not queries:
        problems.append("no queries")
    if problems:
        raise GoldenSetError(f"{path}:\n- " + "\n- ".join(problems))
    return GoldenSet(
        name=raw.get("name", path.stem),
        version=int(raw.get("version", 0)),
        status=raw.get("status", ""),
        matching=raw.get("matching", ""),
        evidence=evidence,
        queries=queries,
    )
