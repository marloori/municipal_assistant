"""The two golden sets as Phoenix examples (stable ids, self-contained inputs).

Each example carries everything its task needs: the messages, the role, the case
service's state and, for the agent set, the fixture records. A dataset version in
Phoenix is therefore a complete, replayable snapshot (L16 ch6: a run is pinned to its
labels).

The RAG examples are built from Luca's retrieval golden set, unchanged
(`evaluation/golden.py` validates it against the corpus PDFs). Evidence goes into the
expected output with its document ids, pages and terms, so the scorers never need the
corpus. A `follow_up` query with a `context` and an `original` wording runs as a real
two-message chat: the context question, then the original follow-up ("And mattresses?").
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from municipal_assistant.evaluation.agent.golden import (
    DEFAULT_AGENT_GOLDEN,
    DEFAULT_CORPUS,
    DEFAULT_RAG_GOLDEN,
    load_agent_golden,
)
from municipal_assistant.evaluation.agent.harness import fixture_to_dicts
from municipal_assistant.evaluation.golden import Evidence, load_golden

AGENT_DATASET = "municipal-assistant-agent"
RAG_DATASET = "municipal-assistant-rag"


@dataclass(frozen=True)
class Examples:
    name: str  # the Phoenix dataset name
    golden: str  # name@version of the source file
    description: str
    examples: list[dict[str, Any]]


def agent_examples(path: Path = DEFAULT_AGENT_GOLDEN) -> Examples:
    golden = load_agent_golden(path)
    fixture = fixture_to_dicts(golden.fixture)
    examples = [
        {
            "id": case.case_id,
            "input": {
                "turns": list(case.turns),
                "role": case.role,
                "case_service": case.case_service,
                "fixture": fixture,
            },
            "output": case.expect.as_dict(),
            "metadata": {
                "case_id": case.case_id,
                "dimension": case.category,
                "category": case.category,
                "multi_turn": len(case.turns) > 1,
                "note": case.note,
                "golden": f"{golden.name}@v{golden.version}",
            },
        }
        for case in golden.cases
    ]
    return Examples(
        AGENT_DATASET,
        f"{golden.name}@v{golden.version}",
        f"Agent golden set {golden.name} v{golden.version} (tests/eval/agent): "
        "outcome and process contracts of the chat agent behind POST /chat, "
        "with a fixed case service.",
        examples,
    )


def _evidence(item: Evidence) -> dict[str, Any]:
    return {
        "id": item.evidence_id,
        "what": item.what,
        "sources": [
            {
                "document": s.document,
                "file": s.file,
                "document_id": s.document_id,
                "page": s.page,
                "terms": list(s.terms),
            }
            for s in item.sources
        ],
    }


def rag_examples(
    path: Path = DEFAULT_RAG_GOLDEN, corpus_dir: Path = DEFAULT_CORPUS
) -> Examples:
    golden = load_golden(path, corpus_dir)
    raw: Mapping[str, Any] = {
        q["id"]: q for q in json.loads(path.read_text(encoding="utf-8"))["queries"]
    }
    texts = {q.query_id: q.text for q in golden.queries}
    examples = []
    for query in golden.queries:
        item = raw[query.query_id]
        context, original = item.get("context"), item.get("original")
        multi_turn = bool(context and original and context in texts)
        turns = [texts[context], original] if multi_turn else [query.text]
        examples.append(
            {
                "id": query.query_id,
                "input": {
                    "turns": turns,
                    "role": None,
                    "case_service": "ok",
                    "fixture": [],
                },
                "output": {
                    "answerable": query.answerable,
                    "evidence": [_evidence(e) for e in query.evidence],
                    "reference": item.get("expected", ""),
                },
                "metadata": {
                    "case_id": query.query_id,
                    "dimension": query.group,
                    "group": query.group,
                    "multi_turn": multi_turn,
                    "standalone_query": query.text,
                    "note": query.note,
                    "golden": f"{golden.name}@v{golden.version}",
                },
            }
        )
    return Examples(
        RAG_DATASET,
        f"{golden.name}@v{golden.version}",
        f"Retrieval golden set {golden.name} v{golden.version} (tests/eval/retrieval), "
        "run through the whole agent: retrieval and generation scored separately "
        "(L16).",
        examples,
    )
