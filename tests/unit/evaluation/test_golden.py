"""Golden set loading: the real file is consistent with the corpus; broken labels are reported."""

import hashlib
import json
from pathlib import Path

import pymupdf
import pytest
from municipal_assistant.evaluation.golden import GROUPS, GoldenSetError, load_golden
from municipal_assistant.ingestion.pipeline import document_id_for

REPO = Path(__file__).resolve().parents[3]
GOLDEN = REPO / "tests/eval/retrieval/v1/golden.json"
CORPUS = REPO / "data/corpus"


def test_the_versioned_golden_set_is_valid_against_the_corpus():
    golden = load_golden(GOLDEN, CORPUS)
    groups = {group: [q for q in golden.queries if q.group == group] for group in GROUPS}
    assert len(groups["client"]) == 20  # the client's question sheet, Q01..Q20
    assert all(not q.answerable for q in groups["unanswerable"])
    assert all(q.max_rank for q in groups["canary"])
    smoke = next(q for q in golden.queries if q.query_id == "C01")
    assert "domestic water supply" in smoke.text


def write_pdf(path: Path, pages: int) -> None:
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page()
    document.save(path)


def golden_file(tmp_path: Path, **changes) -> Path:
    raw = {
        "name": "test",
        "version": 1,
        "documents": {"guide": "guide.pdf"},
        "evidence": {
            "fact": {
                "what": "A fact",
                "sources": [{"document": "guide", "page": 2, "terms": ["x"]}],
            }
        },
        "queries": [{"id": "Q1", "group": "client", "query": "Where?", "evidence": ["fact"]}],
    }
    raw.update(changes)
    path = tmp_path / "golden.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    directory = tmp_path / "corpus"
    directory.mkdir()
    write_pdf(directory / "guide.pdf", pages=2)
    return directory


def test_a_valid_set_resolves_document_ids_from_the_file_bytes(tmp_path, corpus):
    golden = load_golden(golden_file(tmp_path), corpus)
    [source] = golden.queries[0].evidence[0].sources
    expected = document_id_for(hashlib.sha256((corpus / "guide.pdf").read_bytes()).hexdigest())
    assert (source.document_id, source.file, source.page) == (expected, "guide.pdf", 2)
    assert golden.queries[0].answerable


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"documents": {"guide": "missing.pdf"}}, "not found"),
        ({"documents": {"guide": "../guide.pdf"}}, "not found"),
        (
            {"evidence": {"fact": {"sources": [{"document": "guide", "page": 3, "terms": ["x"]}]}}},
            "outside 1..2",
        ),
        (
            {"evidence": {"fact": {"sources": [{"document": "other", "page": 1, "terms": ["x"]}]}}},
            "unknown document",
        ),
        (
            {"evidence": {"fact": {"sources": [{"document": "guide", "page": 1, "terms": [" "]}]}}},
            "non-empty terms",
        ),
        (
            {"queries": [{"id": "Q1", "group": "client", "query": "?", "evidence": ["nope"]}]},
            "unknown evidence",
        ),
        (
            {"queries": [{"id": "Q1", "group": "chat", "query": "?", "evidence": ["fact"]}]},
            "unknown group",
        ),
        (
            {
                "queries": [
                    {"id": "U1", "group": "unanswerable", "query": "?", "evidence": ["fact"]}
                ]
            },
            "cannot list evidence",
        ),
        (
            {
                "queries": [
                    {"id": "Q1", "group": "client", "query": "?", "evidence": ["fact"]},
                    {"id": "Q2", "group": "client", "query": "?", "evidence": []},
                ]
            },
            "needs a note",
        ),
        (
            {"queries": [{"id": "C1", "group": "canary", "query": "?", "evidence": ["fact"]}]},
            "max_rank",
        ),
        (
            {
                "queries": [
                    {"id": "Q1", "group": "client", "query": "?", "evidence": ["fact"]},
                    {"id": "Q1", "group": "client", "query": "?", "evidence": ["fact"]},
                ]
            },
            "duplicate id",
        ),
        (
            {"queries": [{"id": "U1", "group": "unanswerable", "query": "?", "note": "n"}]},
            "never used",
        ),
    ],
)
def test_every_inconsistency_is_reported(tmp_path, corpus, changes, message):
    with pytest.raises(GoldenSetError, match=message):
        load_golden(golden_file(tmp_path, **changes), corpus)
