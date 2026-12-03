"""Retrieval evaluation (Step 3): one command, rerunnable as a regression check.

It runs the golden set (tests/eval/retrieval/v1/golden.json) through
`Retriever.search`, the same search the chat agent uses, for one or more
variants (embedding model, query instruction, retrieval mode), and writes:

- output/retrieval/<timestamp>/results.json: every rank and hit (git-ignored);
- docs/retrieval-eval.md: the generated report (do not edit it by hand).

Before measuring, every label is checked against the indexed chunks: a source
that no chunk satisfies is a wrong label or an extraction regression, and the
run stops (exit code 2) rather than reporting a misleading score.

A variant with another embedding model is measured on an `eval__` copy of the
index: the stored chunks are re-embedded with that model (same chunk ids,
payloads and BM25 vectors), so no OCR is repeated and the application's
collection is never touched.

Usage (from the repo root; Qdrant and the embedding endpoint must be running,
and the corpus ingested):

    uv run python -m municipal_assistant.evaluation.retrieval_eval
    uv run python -m municipal_assistant.evaluation.retrieval_eval --experiment all
    uv run python -m municipal_assistant.evaluation.retrieval_eval --check --min-recall 0.9

`--check` runs only the configured retrieval (Settings) and exits with 1 when
a canary misses its rank or recall@k falls below `--min-recall`.
"""

import argparse
import hashlib
import json
import logging
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from qdrant_client import QdrantClient

from municipal_assistant.config import Settings, get_settings
from municipal_assistant.evaluation.golden import GROUPS, GoldenSet, GoldenSetError, load_golden
from municipal_assistant.evaluation.metrics import (
    KS,
    Hit,
    QueryOutcome,
    evidence_ranks,
    latency_ms,
    paired_comparison,
    score_spread,
    sign_test,
    summarise,
    unmatched_sources,
)
from municipal_assistant.ingestion.chunking import chunk_document, embedding_text
from municipal_assistant.ingestion.embeddings import (
    DEFAULT_QUERY_INSTRUCTION,
    DenseEmbedder,
    OpenAICompatibleEmbedder,
    sparse_document_vector,
)
from municipal_assistant.ingestion.extraction import DocumentContent
from municipal_assistant.ingestion.index import ChunkIndex, DocumentRecord, collection_name
from municipal_assistant.ingestion.ocr import RapidOcrEngine
from municipal_assistant.ingestion.pipeline import document_id_for, extract_pdf
from municipal_assistant.retrieval.rerank import FastEmbedReranker, Reranker
from municipal_assistant.retrieval.search import RetrievalConfig, RetrievalResult, Retriever

logger = logging.getLogger(__name__)

DEFAULT_GOLDEN = Path("tests/eval/retrieval/v1/golden.json")
DEPTH = 20  # hits kept per query: every k up to 20 is computed from one search
EVAL_PREFIX = "eval__"

SearchFunction = Callable[[str, int], RetrievalResult]
REFERENCE_LABEL = "dense (reference)"
REFERENCE_MODEL = "qwen3-embedding:0.6b"
CONFIGURED_PREFIX = "configured"


@dataclass(frozen=True)
class Variant:
    """One configuration under test.

    Attributes:
        reranker_model: A fastembed cross-encoder, used when
            `retrieval.rerank_candidates` > 0.
        chunk_max_tokens: None measures the chunks as indexed; a number
            re-chunks the extracted corpus with that cap into an `eval__` index.
    """

    label: str
    embedding_model: str
    query_instruction: str
    retrieval: RetrievalConfig
    reranker_model: str = ""
    chunk_max_tokens: int | None = None


@dataclass(frozen=True)
class Run:
    variant: Variant
    outcomes: list[QueryOutcome]
    unmatched: tuple[str, ...] = ()  # golden sources this variant's chunks cannot satisfy


def configured_variant(settings: Settings) -> Variant:
    """The retrieval the application runs today (Settings)."""
    retrieval = RetrievalConfig.from_settings(settings)
    return Variant(
        label=f"{CONFIGURED_PREFIX} ({retrieval.mode})",
        embedding_model=settings.embedding_model,
        query_instruction=settings.embedding_query_instruction,
        retrieval=retrieval,
    )


# The task wording of the Qwen3-Embedding model card, in its exact format ("Query:" without a space).
QWEN_GENERIC_INSTRUCTION = (
    "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"
)


def reference_variant(settings: Settings) -> Variant:
    """The Step 2 retrieval (dense, project instruction): the fixed reference of every comparison.

    Fixed rather than read from Settings, so a comparison keeps its meaning
    after the configured retrieval or model changes. It names the Ollama
    model: comparisons are a development tool (`baseline` and `--check` read
    Settings).
    """
    return Variant(
        REFERENCE_LABEL,
        REFERENCE_MODEL,
        DEFAULT_QUERY_INSTRUCTION,
        RetrievalConfig(mode="dense"),
    )


def _changed(base: Variant, label: str, **changes) -> Variant:
    """`base` with changes to variant fields (model, instruction, reranker, chunking)
    or, for any other name, to retrieval fields."""
    fields = {
        name: changes.pop(name, getattr(base, name))
        for name in ("embedding_model", "query_instruction", "reranker_model", "chunk_max_tokens")
    }
    return Variant(label, retrieval=replace(base.retrieval, **changes), **fields)


def experiment_variants(name: str, settings: Settings) -> list[Variant]:
    """Named groups of variants. Each starts with the reference and changes one thing per variant.

    The "models" experiment names Ollama models: it is a development
    comparison. On release day, `baseline` and `--check` read the model from
    Settings.
    """
    reference = reference_variant(settings)
    # The hybrid the later experiments build on, chosen from "modes" (D-015): RRF k=60 ties
    # DBSF at recall@5, leads at recall@8 and @10, and uses ranks only, so it does not
    # depend on how a model's scores are distributed.
    hybrid = _changed(reference, "hybrid RRF k=60", mode="hybrid", rrf_k=60)
    # The base of the reranking and chunking experiments: the hybrid with the model chosen
    # in "models" (D-016). bge-m3 is trained without query instructions.
    best = _changed(hybrid, "bge-m3 hybrid", embedding_model="bge-m3", query_instruction="")
    if name == "baseline":
        return [configured_variant(settings)]
    if name == "modes":
        return [
            reference,
            _changed(reference, "sparse (BM25 only)", mode="sparse"),
            _changed(reference, "hybrid RRF k=2", mode="hybrid", rrf_k=2),
            _changed(reference, "hybrid RRF k=10", mode="hybrid", rrf_k=10),
            hybrid,
            _changed(reference, "hybrid DBSF", mode="hybrid", fusion="dbsf"),
        ]
    if name == "instruction":
        return [
            reference,
            _changed(
                reference,
                "dense, Qwen generic instruction",
                query_instruction=QWEN_GENERIC_INSTRUCTION,
            ),
            _changed(reference, "dense, no instruction", query_instruction=""),
        ]
    if name == "candidates":
        return [
            reference,
            _changed(hybrid, "hybrid RRF k=60, 10 candidates", candidates=10),
            hybrid,
            _changed(hybrid, "hybrid RRF k=60, 40 candidates", candidates=40),
            best,
            _changed(best, f"{best.label}, 40 candidates", candidates=40),
        ]
    if name == "weights":
        return [
            reference,
            _changed(hybrid, "hybrid RRF k=60, BM25 weight 0.5", sparse_weight=0.5),
            hybrid,
            _changed(hybrid, "hybrid RRF k=60, BM25 weight 2", sparse_weight=2.0),
        ]
    if name == "combined":
        return [
            reference,
            hybrid,
            _changed(
                hybrid,
                "hybrid RRF k=60, Qwen generic instruction",
                query_instruction=QWEN_GENERIC_INSTRUCTION,
            ),
        ]
    if name == "models":
        # bge-m3 is trained without query instructions; Qwen3 models get the project's.
        return [
            reference,
            _changed(reference, "bge-m3 dense", embedding_model="bge-m3", query_instruction=""),
            _changed(reference, "qwen3-embedding:4b dense", embedding_model="qwen3-embedding:4b"),
            # Higher-precision tags, closer to the bf16 weights vLLM serves on the Spark.
            *(
                _changed(reference, f"{model} dense", embedding_model=model)
                for model in ("qwen3-embedding:4b-fp16", "qwen3-embedding:8b-q8_0")
            ),
            hybrid,
            best,
            _changed(hybrid, "qwen3-embedding:4b hybrid", embedding_model="qwen3-embedding:4b"),
            *(
                _changed(hybrid, f"{model} hybrid", embedding_model=model)
                for model in ("qwen3-embedding:4b-fp16", "qwen3-embedding:8b-q8_0")
            ),
        ]
    if name == "rerank":
        return [
            reference,
            best,
            *(
                _changed(
                    best, f"{best.label} + {short} (20)", reranker_model=model, rerank_candidates=20
                )
                for short, model in RERANKERS
            ),
            _changed(
                best,
                f"{best.label} + bge-reranker-v2-m3 (40)",
                reranker_model="BAAI/bge-reranker-v2-m3",
                rerank_candidates=40,
                candidates=40,
            ),
        ]
    if name == "chunking":
        return [
            reference,
            best,
            # Control: re-chunking at the indexed cap must reproduce the indexed results.
            _changed(best, f"{best.label}, re-chunked at 350 (control)", chunk_max_tokens=350),
            _changed(best, f"{best.label}, chunks <= 200 tokens", chunk_max_tokens=200),
            _changed(best, f"{best.label}, chunks <= 500 tokens", chunk_max_tokens=500),
        ]
    raise ValueError(f"Unknown experiment {name!r}; known: {', '.join(EXPERIMENTS)}")


EXPERIMENTS = (
    "baseline",
    "modes",
    "instruction",
    "candidates",
    "weights",
    "combined",
    "models",
    "rerank",
    "chunking",
)
# Cross-encoders available in fastembed (ONNX), from the fastest to the largest.
RERANKERS = (
    ("MiniLM-L12", "Xenova/ms-marco-MiniLM-L-12-v2"),
    ("jina-v2-multilingual", "jinaai/jina-reranker-v2-base-multilingual"),
    ("bge-reranker-v2-m3-int8", "BAAI/bge-reranker-v2-m3-int8"),
    ("bge-reranker-v2-m3", "BAAI/bge-reranker-v2-m3"),
)


def evaluate(golden: GoldenSet, search: SearchFunction, depth: int = DEPTH) -> list[QueryOutcome]:
    """Run every golden query once and rank its evidence in the top `depth` hits.

    The first query is sent once more beforehand, untimed: it loads the model
    on the endpoint, which would otherwise inflate the first latency.
    """
    search(golden.queries[0].text, 1)
    outcomes = []
    for query in golden.queries:
        result = search(query.text, depth)
        payloads = [hit.payload for hit in result.hits]
        hits = tuple(
            Hit(
                rank=rank,
                chunk_id=hit.chunk_id,
                document_id=hit.payload.get("document_id", ""),
                title=hit.payload.get("title", ""),
                page=hit.payload.get("page", 0),
                pages=tuple(hit.payload.get("pages", [])),
                score=hit.score,
                tokens=hit.payload.get("tokens", 0),
            )
            for rank, hit in enumerate(result.hits, 1)
        )
        outcomes.append(QueryOutcome(query, evidence_ranks(query, payloads), hits, result.seconds))
    return outcomes


def variant_index(
    client: QdrantClient, source: ChunkIndex, model: str, embedder: DenseEmbedder
) -> ChunkIndex:
    """An `eval__` index holding the source chunks embedded with `model`, rebuilt when stale."""
    target = ChunkIndex(client, EVAL_PREFIX + collection_name(model))
    stored = source.stored_chunks()
    if {c.chunk_id for c in target.stored_chunks()} == {c.chunk_id for c in stored}:
        return target
    if client.collection_exists(target.collection):
        client.delete_collection(target.collection)
    if not stored:
        return target
    texts = [
        embedding_text(c.payload.get("title", ""), c.payload.get("section", ""), c.payload["text"])
        for c in stored
    ]
    logger.info("Embedding %d chunks with %s into %s", len(texts), model, target.collection)
    dense = embedder.embed_documents(texts)
    target.ensure_collection(len(dense[0]))
    target.put_chunks(stored, dense, [sparse_document_vector(text) for text in texts])
    return target


def extract_corpus(corpus_dir: Path, ocr_model_dir: Path) -> list[tuple[str, str, DocumentContent]]:
    """(document id, sha256, content) of every corpus PDF, extracted as ingestion does."""
    ocr = RapidOcrEngine(ocr_model_dir)
    contents = []
    for path in sorted(corpus_dir.glob("*.pdf")):
        data = path.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()
        result = extract_pdf(data, path.name, ocr)
        if result.content is not None:
            contents.append((document_id_for(sha256), sha256, result.content))
    return contents


def chunked_index(
    client: QdrantClient,
    contents: Sequence[tuple[str, str, DocumentContent]],
    model: str,
    embedder: DenseEmbedder,
    max_tokens: int,
    overlap_share: float,
) -> ChunkIndex:
    """An `eval__` index of the corpus re-chunked with `max_tokens`, rebuilt when its chunks differ.

    Chunk ids are deterministic (document, position, content), so an index
    whose ids match the new chunking is already up to date.
    """
    target = ChunkIndex(client, f"{EVAL_PREFIX}{collection_name(model)}__c{max_tokens}")
    chunked = [
        (
            document_id,
            sha256,
            content,
            chunk_document(document_id, content, max_tokens, overlap_share),
        )
        for document_id, sha256, content in contents
    ]
    wanted = {chunk.chunk_id for *_, chunks in chunked for chunk in chunks}
    if {c.chunk_id for c in target.stored_chunks()} == wanted:
        return target
    if client.collection_exists(target.collection):
        client.delete_collection(target.collection)
    logger.info("Indexing %d chunks (cap %d) with %s", len(wanted), max_tokens, model)
    for document_id, sha256, content, chunks in chunked:
        dense = embedder.embed_documents([chunk.embed_text for chunk in chunks])
        target.ensure_collection(len(dense[0]))
        record = DocumentRecord(
            document_id, content.title, content.page_count, len(chunks), "eval", "eval", sha256
        )
        target.add_document(
            record, chunks, dense, [sparse_document_vector(c.embed_text) for c in chunks]
        )
    return target


# --- Report -------------------------------------------------------------------


def _pct(value: float) -> str:
    return f"{100 * value:.1f}"


def _ms(value: float) -> str:
    return f"{value:.0f}"


def _describe(variant: Variant) -> str:
    config = variant.retrieval
    parts = [variant.embedding_model, config.mode]
    if config.mode == "hybrid":
        if config.fusion == "rrf":
            parts.append(f"RRF k={config.rrf_k}, BM25 weight {config.sparse_weight:g}")
        else:
            parts.append("DBSF (in Qdrant)")
        parts.append(f"{config.candidates} candidates per branch")
    if config.mode != "sparse":
        parts.append("with instruction" if variant.query_instruction else "no instruction")
    if config.rerank_candidates:
        parts.append(f"reranked by {variant.reranker_model} (top {config.rerank_candidates})")
    if variant.chunk_max_tokens is not None:
        parts.append(f"re-chunked at {variant.chunk_max_tokens} tokens")
    return ", ".join(parts)


def _summary_table(runs: Sequence[Run]) -> list[str]:
    columns = [
        "Variant",
        *(f"recall@{k}" for k in KS),
        "complete@5",
        "hit@5",
        "MRR",
        "tokens@5",
        "embed p50 ms",
        "search p50 ms",
        "rerank p50 ms",
        "total p95 ms",
    ]
    lines = ["| " + " | ".join(columns) + " |", "|" + " --- |" * len(columns)]
    for run in runs:
        summary = summarise(run.outcomes)
        lines.append(
            f"| {run.variant.label} | "
            + " | ".join(_pct(summary[f"recall@{k}"]) for k in KS)
            + f" | {_pct(summary['complete@5'])} | {_pct(summary['hit@5'])}"
            + f" | {summary['mrr']:.3f} | {summary['tokens@5']:.0f}"
            + f" | {_ms(latency_ms(run.outcomes, 'embed')['p50'])}"
            + f" | {_ms(latency_ms(run.outcomes, 'search')['p50'])}"
            + f" | {_ms(latency_ms(run.outcomes, 'rerank')['p50'])}"
            + f" | {_ms(latency_ms(run.outcomes)['p95'])} |"
        )
    return lines


def _group_table(run: Run) -> list[str]:
    lines = [
        "| Group | Answerable queries | recall@3 | recall@5 | recall@10 | complete@5 | MRR |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for group in GROUPS:
        outcomes = [o for o in run.outcomes if o.query.group == group]
        summary = summarise(outcomes)
        if not summary["queries"]:
            continue
        lines.append(
            f"| {group} | {summary['queries']:.0f} | {_pct(summary['recall@3'])}"
            f" | {_pct(summary['recall@5'])} | {_pct(summary['recall@10'])}"
            f" | {_pct(summary['complete@5'])} | {summary['mrr']:.3f} |"
        )
    return lines


def _rank_text(rank: int | None) -> str:
    return str(rank) if rank is not None else f">{DEPTH}"


def _query_table(run: Run, titles: dict[str, str]) -> list[str]:
    lines = [
        "| Query | Group | Evidence ranks | recall@5 | Top hit |",
        "| --- | --- | --- | --- | --- |",
    ]
    for outcome in run.outcomes:
        ranks = (
            ", ".join(f"{e}: {_rank_text(r)}" for e, r in outcome.ranks.items()) or "(unanswerable)"
        )
        top = outcome.hits[0] if outcome.hits else None
        top_text = f"{titles.get(top.document_id, top.title)} p.{top.page}" if top else "-"
        recall = _pct(outcome.recall_at(5)) if outcome.query.answerable else "-"
        lines.append(
            f"| {outcome.query.query_id} | {outcome.query.group} | {ranks} | {recall} | {top_text} |"
        )
    return lines


def _missed(run: Run, k: int) -> list[str]:
    lines = []
    for outcome in run.outcomes:
        for item in outcome.query.evidence:
            rank = outcome.ranks[item.evidence_id]
            if rank is None or rank > k:
                where = "; ".join(f"{s.document} p.{s.page}" for s in item.sources)
                lines.append(
                    f"- {outcome.query.query_id} `{item.evidence_id}` ({where}):"
                    f" rank {_rank_text(rank)}. {item.what}."
                )
    return lines or ["- None."]


def _canaries(run: Run) -> list[str]:
    lines = ["| Canary | Max rank | Evidence ranks | Passed |", "| --- | --- | --- | --- |"]
    for outcome in run.outcomes:
        if outcome.query.group != "canary":
            continue
        ranks = ", ".join(_rank_text(rank) for rank in outcome.ranks.values())
        passed = "yes" if outcome.canary_passed() else "**no**"
        lines.append(
            f"| {outcome.query.query_id} | {outcome.query.max_rank} | {ranks} | {passed} |"
        )
    return lines


def _spread_table(runs: Sequence[Run]) -> list[str]:
    lines = [
        "| Variant | Answerable: min / median / max | Unanswerable: min / median / max |",
        "| --- | --- | --- |",
    ]
    for run in runs:
        if run.variant.retrieval.mode != "dense":
            continue  # fusion and BM25 scores are not similarities
        spread = score_spread(run.outcomes)
        cells = [
            " / ".join(f"{spread[label][key]:.3f}" for key in ("min", "median", "max"))
            if label in spread
            else "-"
            for label in ("answerable", "unanswerable")
        ]
        lines.append(f"| {run.variant.label} | {cells[0]} | {cells[1]} |")
    return lines


def _paired(runs: Sequence[Run]) -> list[str]:
    if len(runs) < 2:
        return ["Only one variant was run."]
    baseline = next((r for r in runs if r.variant.label == REFERENCE_LABEL), runs[0])
    lines = [
        f"Against **{baseline.variant.label}**, query by query (answerable queries). p is the"
        " two-sided exact sign test on wins against losses; with this many variants, a p"
        " near 0.05 can appear by chance.",
        "",
        "| Variant | recall@5 wins / ties / losses | p | recall@10 wins / ties / losses | p |",
        "| --- | --- | --- | --- | --- |",
    ]
    for run in runs:
        if run is baseline:
            continue
        cells = []
        for k in (5, 10):
            wins, ties, losses = paired_comparison(baseline.outcomes, run.outcomes, k)
            cells += [f"{wins} / {ties} / {losses}", f"{sign_test(wins, losses):.3f}"]
        lines.append(f"| {run.variant.label} | " + " | ".join(cells) + " |")
    return lines


def _groups_across(runs: Sequence[Run]) -> list[str]:
    groups = [
        g
        for g in GROUPS
        if any(o.query.group == g and o.query.answerable for o in runs[0].outcomes)
    ]
    lines = [
        "| Variant | " + " | ".join(groups) + " |",
        "|" + " --- |" * (len(groups) + 1),
    ]
    for run in runs:
        cells = [
            _pct(summarise([o for o in run.outcomes if o.query.group == g])["recall@5"])
            for g in groups
        ]
        lines.append(f"| {run.variant.label} | " + " | ".join(cells) + " |")
    return lines


def render_report(golden: GoldenSet, runs: Sequence[Run], meta: dict) -> str:
    """The Markdown report.

    Comparisons are made against the reference variant (dense, Step 2) when it
    was run; the detailed sections describe the configured retrieval when it
    was run. Otherwise both use the first run.
    """
    focus = next((r for r in runs if r.variant.label.startswith(CONFIGURED_PREFIX)), runs[0])
    titles = meta.get("titles", {})
    answerable = sum(query.answerable for query in golden.queries)
    lines = [
        "# Retrieval evaluation",
        "",
        "Generated by `uv run python -m municipal_assistant.evaluation.retrieval_eval"
        + (f" --experiment {' '.join(meta['experiments'])}`" if meta.get("experiments") else "`")
        + f" on {meta['generated']}. Do not edit by hand: rerun the command."
        " The analysis and the choice are in `docs/decisions.md`.",
        "",
        f"- **Golden set:** `{golden.name}` v{golden.version} ({golden.status}):"
        f" {len(golden.queries)} queries, {answerable} answerable,"
        f" {len(golden.queries) - answerable} unanswerable; {len(golden.evidence)} evidence items.",
        f"- **Index:** `{meta['collection']}`, {meta['documents']} documents,"
        f" {meta['chunks']} chunks.",
        f"- **Embedding endpoint:** `{meta['embedding_base_url']}`. Development hardware"
        " (Ollama, RTX 5080): release latency on vLLM will differ.",
        f"- **Matching:** {golden.matching}",
        f"- **Depth:** the top {DEPTH} hits are kept per query; ranks beyond are shown as"
        f" `>{DEPTH}`.",
        "",
        "Metrics are means over answerable queries, in percent (MRR as a fraction)."
        " recall@k is the share of a query's evidence items in the top k; complete@k the share"
        " of queries with all their items in the top k; tokens@5 the estimated context size of"
        " the top 5 chunks.",
        "",
        "## Variants",
        "",
        *[
            f"- **{run.variant.label}**: {_describe(run.variant)}."
            + (
                f" {len(run.unmatched)} golden sources cannot be satisfied by its chunks"
                " (a term split across chunks), so those items count as not retrieved."
                if run.unmatched
                else ""
            )
            for run in runs
        ],
        "",
        "## Summary",
        "",
        *_summary_table(runs),
        "",
        "## recall@5 by group",
        "",
        *_groups_across(runs),
        "",
        "## Paired comparison",
        "",
        *_paired(runs),
        "",
        "## Top-1 similarity, answerable against unanswerable (dense variants)",
        "",
        "If the two ranges overlap, a similarity threshold cannot decide abstention alone.",
        "",
        *_spread_table(runs),
        "",
        f"## Detail: {focus.variant.label}",
        "",
        "### By group",
        "",
        *_group_table(focus),
        "",
        "### Canaries",
        "",
        *_canaries(focus),
        "",
        "### Evidence outside the top 5",
        "",
        *_missed(focus, 5),
        "",
        "### Per query",
        "",
        *_query_table(focus, titles),
        "",
    ]
    return "\n".join(lines)


# --- Results file ---------------------------------------------------------------


def results_json(golden: GoldenSet, runs: Sequence[Run], meta: dict) -> dict:
    return {
        "meta": meta,
        "golden": {"name": golden.name, "version": golden.version, "status": golden.status},
        "runs": [
            {
                "variant": {
                    "label": run.variant.label,
                    "embedding_model": run.variant.embedding_model,
                    "query_instruction": run.variant.query_instruction,
                    "retrieval": asdict(run.variant.retrieval),
                    "reranker_model": run.variant.reranker_model,
                    "chunk_max_tokens": run.variant.chunk_max_tokens,
                },
                "unmatched_sources": list(run.unmatched),
                "summary": summarise(run.outcomes),
                "latency_ms": {
                    "embed": latency_ms(run.outcomes, "embed"),
                    "search": latency_ms(run.outcomes, "search"),
                    "total": latency_ms(run.outcomes),
                },
                "queries": [
                    {
                        "id": outcome.query.query_id,
                        "group": outcome.query.group,
                        "ranks": outcome.ranks,
                        "seconds": outcome.seconds,
                        "hits": [asdict(hit) for hit in outcome.hits],
                    }
                    for outcome in run.outcomes
                ],
            }
            for run in runs
        ],
    }


# --- Command line ---------------------------------------------------------------


def _embedder(settings: Settings, variant: Variant) -> OpenAICompatibleEmbedder:
    return OpenAICompatibleEmbedder(
        settings.embedding_base_url,
        settings.embedding_api_key.get_secret_value(),
        variant.embedding_model,
        settings.embedding_batch_size,
        settings.embedding_timeout_s,
        query_instruction=variant.query_instruction,
    )


def check_failures(outcomes: Sequence[QueryOutcome], min_recall: float | None, k: int) -> list[str]:
    """Regression-gate failures: canaries out of rank, recall@k under the minimum."""
    failures = [
        f"canary {o.query.query_id} out of rank: {o.ranks}"
        for o in outcomes
        if not o.canary_passed()
    ]
    recall = summarise(outcomes, ks=(k,)).get(f"recall@{k}", 0.0)
    if min_recall is not None and recall < min_recall:
        failures.append(f"recall@{k} {recall:.3f} below the minimum {min_recall:.3f}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate retrieval on the golden set.")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--corpus", type=Path, default=Path("data/corpus"))
    parser.add_argument("--experiment", nargs="+", default=["baseline"], help="or: all")
    parser.add_argument("--report", type=Path, default=Path("docs/retrieval-eval.md"))
    parser.add_argument("--output", type=Path, default=Path("output/retrieval"))
    parser.add_argument("--check", action="store_true", help="Regression gate, no report")
    parser.add_argument("--min-recall", type=float, default=None)
    parser.add_argument(
        "--k", type=int, default=None, help="k for --min-recall (default: Settings)"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = get_settings()
    try:
        golden = load_golden(args.golden, args.corpus)
    except GoldenSetError as error:
        logger.error("%s", error)
        return 2
    client = QdrantClient(url=settings.qdrant_url)
    source = ChunkIndex(client, collection_name(settings.embedding_model))
    stored = source.stored_chunks()
    if not stored:
        logger.error("Collection %s is empty: ingest the corpus first.", source.collection)
        return 2
    missing = unmatched_sources(golden, [chunk.payload for chunk in stored])
    if missing:
        logger.error("Golden sources that no indexed chunk satisfies:\n- %s", "\n- ".join(missing))
        return 2

    experiments = list(EXPERIMENTS) if args.experiment == ["all"] else args.experiment
    if args.check:
        variants = [configured_variant(settings)]
    else:
        try:
            variants = [v for name in experiments for v in experiment_variants(name, settings)]
        except ValueError as error:
            logger.error("%s", error)
            return 2
        variants = list({variant.label: variant for variant in variants}.values())

    runs = []
    contents: list[tuple[str, str, DocumentContent]] = []
    rerankers: dict[str, Reranker] = {}
    for variant in variants:
        embedder = _embedder(settings, variant)
        unmatched: list[str] = []
        if variant.chunk_max_tokens is not None:
            if not contents:
                logger.info("Extracting the corpus for the chunking variants (OCR included)")
                contents = extract_corpus(args.corpus, settings.ocr_model_dir)
            index = chunked_index(
                client,
                contents,
                variant.embedding_model,
                embedder,
                variant.chunk_max_tokens,
                settings.chunk_overlap_share,
            )
            unmatched = unmatched_sources(golden, [c.payload for c in index.stored_chunks()])
        elif variant.embedding_model == settings.embedding_model:
            index = source
        else:
            index = variant_index(client, source, variant.embedding_model, embedder)
        reranker = None
        if variant.retrieval.rerank_candidates:
            if variant.reranker_model not in rerankers:
                try:
                    rerankers[variant.reranker_model] = FastEmbedReranker(
                        variant.reranker_model, settings.reranker_cache_dir
                    )
                except ImportError:
                    logger.error("Reranking variants need fastembed: uv sync --group rerank")
                    return 2
            reranker = rerankers[variant.reranker_model]
        retriever = Retriever(index, embedder, variant.retrieval, reranker)
        outcomes = evaluate(golden, lambda text, k, r=retriever: r.search(text, k))
        summary = summarise(outcomes)
        logger.info(
            "%-40s recall@5 %.3f  recall@10 %.3f  MRR %.3f",
            variant.label,
            summary["recall@5"],
            summary["recall@10"],
            summary["mrr"],
        )
        runs.append(Run(variant, outcomes, tuple(unmatched)))

    if args.check:
        k = args.k or settings.retrieval_k
        failures = check_failures(runs[0].outcomes, args.min_recall, k)
        for failure in failures:
            logger.error("FAIL %s", failure)
        logger.info("Retrieval check: %s", "failed" if failures else "passed")
        return 1 if failures else 0

    titles: dict[str, str] = {}
    for chunk in stored:
        titles.setdefault(chunk.payload.get("document_id", ""), chunk.payload.get("title", ""))
    meta = {
        "generated": datetime.now(UTC).isoformat(timespec="seconds"),
        "experiments": experiments if experiments != ["baseline"] else [],
        "collection": source.collection,
        "documents": len(titles),
        "chunks": len(stored),
        "embedding_base_url": settings.embedding_base_url,
        "titles": titles,
    }
    run_dir = args.output / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(
        json.dumps(results_json(golden, runs, meta), indent=2), encoding="utf-8"
    )
    args.report.write_text(render_report(golden, runs, meta), encoding="utf-8", newline="\n")
    logger.info("Report: %s  Results: %s", args.report, run_dir / "results.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
