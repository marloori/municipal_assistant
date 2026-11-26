# Project status and where to resume

**Updated: 2026-11-26 11:32 (Thursday). Release: Friday 4 December 2026.**

This file is the entry point for a new conversation: read it after `CLAUDE.md`. The day-by-day history is in `docs/journal/`, and the reasons behind each choice are in `docs/decisions.md` (D-001 to D-013).

## Where we are

| Step | State |
| --- | --- |
| 0 Setup | done |
| 1 Corpus audit (safety checks) | done: 12/12 clean, policy D-007 |
| 2 Ingestion and API (2a extraction, 2b OCR, 2c chunks and Qdrant, 2d API) | done: 12/12 PDFs `201 ready` over HTTP |
| 3 Retrieval evaluation | **next (not started)** |
| 3b Guardrail and admin quarantine review | P1, after Step 3 |
| 4 PostgreSQL: users, roles, audit log, login, admin endpoints | not started (can run in parallel) |
| 5 Dummy case service | not started; proposed for Lorenzo |
| 6 Chat agent and `POST /chat` | not started; unassigned |
| 7 Frontend | UI done against a mock; to be wired to the real API after Steps 4 and 6 |
| 8 Acceptance runner | not started; unassigned |
| 9 Docker arm64 and runbook | not started (first build was due by 30 Nov) |
| 9b Streamlit back-office | P1; proposed for Lorenzo |

Tests: 180 passing (`uv run pytest`). There is no GitHub remote and no commit yet.

## How to resume (commands, from `D:\fusionlab`)

```
docker compose up -d qdrant postgres
uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000
uv run python -m municipal_assistant.ingestion.ingest_corpus data/corpus --app-url http://127.0.0.1:8000
uv run pytest ; uv run ruff check . ; uv run ty check
```

**State of the services.** Qdrant already holds the 12 documents (collection `chunks__qwen3-embedding-0-6b`). Ollama serves `qwen3-embedding:0.6b`. The OCR models are in `models/ocr/`.

## Next step: Step 3, retrieval evaluation (plan)

1. **Golden set.**
   - The 20 questions of `data/eval/latentia-client-questions-20.pdf`. A text version is in `context/legacy/extractions/latentia-client-questions-20.md`.
   - The expected evidence pages from the Workshop 5 `quality_evidence.json`.
   - Paraphrases, follow-ups, unanswerable questions and canary questions.
   - Stored versioned in `tests/eval/`.
2. **Metrics:** hit@k, recall@k and MRR on (document, page), plus latency. One command, rerunnable as a regression check.
3. **Comparisons, one change at a time:**
   - dense against hybrid (dense plus BM25 with RRF in Qdrant, using `query_points` with prefetch);
   - with and without the query instruction;
   - k values;
   - a reranker only if it measurably helps. It must run locally: candidates are bge-reranker or Qwen3-Reranker served by vLLM, still to verify.
   - `bge-m3` as a second embedding candidate.
4. **Output:** `docs/retrieval-eval.md` and a decision entry.

## Open items to keep in mind

- The raster-table refinement (RapidOCR word boxes), when time allows (D-011).
- Upload time is dominated by the visibility OCR. Option: lower its DPI, after measuring.
- The OCR models must be baked into the arm64 Docker image (the DGX may be offline).
- Avast antivirus may interfere with new Python processes: add exclusions if connection resets reappear.
- Ownership of Steps 5, 6, 8 and 10 still has to be agreed with Lorenzo. The GitHub repository and the first commit are still to do.

## Working notes for Claude

- Use `127.0.0.1`, never `localhost`.
- uv downloads need `--system-certs`.
- Build special characters with `chr()` and scan for invisible characters after editing; `\u` escapes get decoded into real characters.
- Talk to the user in Italian; write all artefacts in English.
- Stop for review at the end of each step.
