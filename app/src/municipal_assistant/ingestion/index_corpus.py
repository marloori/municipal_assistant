"""Developer check for Step 2c: index a folder of PDFs directly and run one search.

The release path goes through `POST /documents` (Step 2d); this command calls
the same `ingest_pdf` without HTTP, to verify chunking, embeddings and Qdrant.

Usage:
    uv run python -m municipal_assistant.ingestion.index_corpus data/corpus --recreate
"""

import argparse
import logging
from pathlib import Path

from qdrant_client import QdrantClient

from municipal_assistant.config import get_settings
from municipal_assistant.ingestion.embeddings import OpenAICompatibleEmbedder
from municipal_assistant.ingestion.index import ChunkIndex, collection_name
from municipal_assistant.ingestion.ocr import RapidOcrEngine
from municipal_assistant.ingestion.pipeline import ingest_pdf

logger = logging.getLogger(__name__)
SMOKE_QUESTION = "Who is responsible for the domestic water supply in a directorate home?"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Index PDFs directly and run a smoke search.")
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--recreate", action="store_true", help="Start from an empty collection")
    parser.add_argument("--question", default=SMOKE_QUESTION)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = get_settings()
    client = QdrantClient(url=settings.qdrant_url)
    index = ChunkIndex(client, collection_name(settings.embedding_model))
    if args.recreate and client.collection_exists(index.collection):
        client.delete_collection(index.collection)
    embedder = OpenAICompatibleEmbedder(
        settings.embedding_base_url,
        settings.embedding_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_batch_size,
        settings.embedding_timeout_s,
        query_instruction=settings.embedding_query_instruction,
    )
    ocr = RapidOcrEngine(settings.ocr_model_dir)

    failures = 0
    for path in sorted(args.corpus.glob("*.pdf")):
        result = ingest_pdf(
            path.read_bytes(),
            path.name,
            ocr=ocr,
            embedder=embedder,
            index=index,
            uploaded_by="developer",
            max_tokens=settings.chunk_max_tokens,
            overlap_share=settings.chunk_overlap_share,
        )
        quality = result.quality or {}
        logger.info(
            "%-58s %-8s %3d chunks  missing pages %-6s over cap %d  dup %d  %s",
            path.name[:58],
            result.status,
            result.chunks,
            quality.get("pages_missing", "-"),
            quality.get("over_cap", 0),
            quality.get("duplicates", 0),
            result.seconds,
        )
        failures += result.status != "ready" or bool(quality.get("pages_missing"))

    documents = index.list_documents()
    logger.info(
        "Collection %s: %d documents, %d chunks",
        index.collection,
        len(documents),
        sum(d.chunks for d in documents),
    )
    logger.info("Question: %s", args.question)
    for hit in index.search_dense(embedder.embed_query(args.question), limit=5):
        logger.info(
            "  %.3f  %s  p.%s  %s",
            hit.score,
            hit.payload["title"][:45],
            hit.payload["page"],
            hit.payload["text"][:80].replace("\n", " "),
        )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
